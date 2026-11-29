# CSU AI

CSU AI is a desktop app for CSU students and staff. It connects Claude to the
CSU AI Gateway, so Claude use is billed to your CSU AI budget instead of your
own account. It works with Claude Code (terminal and VS Code) and Claude
Desktop. Your personal Claude subscription is never changed.

The app does three things:

- **Sign in with CSU.** Uses your CSU Microsoft account in the browser.
- **Turn the CSU gateway on or off for Claude Code.** On, Claude Code uses
  your CSU budget. Off, it goes back to your personal login exactly as before.
- **Switch Claude Desktop** between **Claude Pro** (your own account) and the
  **CSU Gateway** with one click. Claude Desktop restarts to switch.

Your remaining CSU AI balance is always at the top of the app.

You need the latest Claude Desktop. Update it before you switch to the CSU
Gateway; the app shows the version it found.

Status: pilot. Nothing is released yet.

## Download

Get the app from [GitHub Releases](https://github.com/CSU-AI/csu-ai-api-switcher/releases)
(none published yet; see [docs/releasing.md](docs/releasing.md)):

| OS | File |
|---|---|
| macOS, Apple silicon | `CSU-AI_<version>_aarch64.dmg` (drag the app to Applications first) |
| macOS, Intel | `CSU-AI_<version>_x64.dmg` |
| Windows x64 / Arm | `CSU-AI_<version>_x64-setup.exe` / `CSU-AI_<version>_arm64-setup.exe` |
| Linux x64 / arm64 | `.deb` (Debian, Ubuntu), `.rpm` (Fedora, RHEL) or `.AppImage` |

The AppImage works too: on first launch the app copies its helper out of the
AppImage mount to `~/.local/share/csu-ai/cli/<version>/`, so Claude Code keeps
working after the AppImage is closed. The Linux packages are built on Ubuntu
22.04 and need glibc 2.35 or newer.

On macOS, move the app to Applications and run it from there, not from the
mounted disk image or Downloads. Claude Code would lose the helper when the
image is ejected (or when macOS runs a quarantined app from a temporary copy),
so the app refuses to turn CSU on from there.

## Using it

Button names below are provisional until the app's UI is final.

1. Open CSU AI and click **Sign in**. Sign in with your CSU account in the
   browser.
2. Click **Turn on** to use your CSU budget in Claude Code. Restart any open
   Claude Code sessions. While CSU is on, Claude Code shows a green
   `CSU AI GATEWAY · $12.40 left` line.
3. Click **Turn off** to go back to your personal Claude account.
4. For Claude Desktop, choose **CSU Gateway** in the Claude Desktop card. If
   Claude Desktop is open, the app asks first, then quits and reopens it (save
   your work in Claude Desktop before you confirm). The first time, Claude
   Desktop sends you to the CSU sign-in page in your browser. Choose
   **Claude Pro** to go back to your own Claude account. The menu-bar (tray)
   icon has the same switch.
5. If the switch says it can't change Claude Desktop, open **Advanced: set up
   manually** in the same card. It saves a profile file and shows how to
   import it in Claude Desktop yourself.

Before you uninstall, use **Prepare to uninstall** (the Windows uninstaller
does this for you) so Claude Code gets your personal settings back and Claude
Desktop goes back to Claude Pro. The Windows uninstaller skips the Claude
Desktop part if Claude Desktop is open; switch to Claude Pro first.

### What does not work on the CSU gateway

Remote Control, cloud sessions, voice dictation, claude.ai connectors, and plan
usage bars are not available. Some web or server-side tools may not work either
(to be confirmed).

Claude Code still sends some background traffic outside the gateway to Anthropic
and other services (version checks, telemetry, release notes). Confirm the
pilot's background traffic settings before publishing this guide.

### Who to ask

<CS support contact / course instructor / office hours>. Include what the
app's status screen shows (it never shows your token).

The desktop app lives in `desktop/` (Tauri). It runs the bundled `csu-ai`
command line tool for every action; see
[docs/cli-json-contract.md](docs/cli-json-contract.md).

- [Advanced: command line](#advanced-command-line)
- [Developer guide](#developer-guide)

---

# Advanced: command line

Most people should use the app. The `csu-ai` command line tool is for power
users and machines without a desktop, such as SSH sessions and HPC login
nodes. It does the same things as the app.

Install it with [uv](https://docs.astral.sh/uv/getting-started/installation/):

```bash
uv tool install <CSU download location of csu-ai>
csu-ai --help
```

| Command | Does |
|---|---|
| `csu-ai login` | Sign in in the browser. No browser (SSH, HPC)? `csu-ai login --device-code` |
| `csu-ai on` | Use your CSU budget in Claude Code. Restart Claude Code afterwards. |
| `csu-ai off` | Go back to your personal Claude account. |
| `csu-ai status` | Shows which mode is on, your sign-in, your balance, and warnings. Never shows your token. |
| `csu-ai desktop on` / `off` | Switch Claude Desktop to the CSU Gateway / back to Claude Pro. Add `--restart` to quit and reopen a running Claude Desktop. |
| `csu-ai desktop status` | Which one Claude Desktop uses. |
| `csu-ai desktop export` | Fallback: write the profile (to Downloads) and print the manual import steps. |
| `csu-ai logout` | Delete the stored sign-in. |

Do not use `/login` in Claude Code to switch: while CSU is on it has no
effect. In Claude Code, `/status` shows the base URL and credential source.

VS Code extension: after `csu-ai on`, add `"claudeCode.disableLoginPrompt": true`
to your VS Code settings so the extension does not ask for an Anthropic sign-in.

If `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN` is set in your shell, remove
it first (`unset ANTHROPIC_API_KEY`); it would be sent instead of your CSU
sign-in. `csu-ai status` warns if it finds one.

On Linux without a desktop keyring, `csu-ai login --allow-plaintext-cache`
keeps the sign-in in a file only you can read (less safe).

---

# Developer guide

## How it works

Claude Code can run an `apiKeyHelper` command to get a gateway credential.
`csu-ai on` sets it to `csu-ai token`, which prints a fresh Entra token.
`csu-ai off` restores the previous settings.

```
Claude Code ──runs every ~5 min──> csu-ai token ──reads──> OS credential store (MSAL cache)
     │                                                        ▲ refresh token
     └── Authorization: Bearer <token> ──> CSU gateway        └─ csu-ai login (browser, once)
```

## Layout

| File | Job |
|---|---|
| `src/csu_ai/cli.py` | Commands and `--json` output. `token` and `statusline` skip argparse for speed. |
| `src/csu_ai/api.py` | One function per command, returning dataclasses (`to_dict()` is the JSON `data`). No printing. |
| `src/csu_ai/config.py` | Paths, `defaults.toml` < `config.toml` < `CSU_AI_*` layers, placeholders. |
| `src/csu_ai/auth.py` | Credential store, hot-path cache read, MSAL login/silent refresh/logout. |
| `src/csu_ai/claude_settings.py` | `on` / `off`: edit `settings.json`, backups, state file, helper path, conflict warnings. |
| `src/csu_ai/desktop.py` | Claude Desktop gateway profile (with banner) and manual import steps. |
| `src/csu_ai/claude_desktop.py` | `desktop on` / `off` / `status`: Claude Desktop's config library, backups, state, quit/relaunch. |
| `src/csu_ai/gateway.py` | `GET /me/budget` and `/v1/models`: status mapping (pure function) and the HTTP call. |
| `src/csu_ai/statusline.py` | Status line text, 60-second balance cache. |
| `src/csu_ai/errors.py` | `CsuAiError` and its stable error codes. |
| `packaging/pyinstaller/` | Frozen sidecar build for the desktop app. |
| `tests/` | pytest. No network, MSAL mocked. |

Dependencies: `msal`, `msal-extensions`, and `secretstorage` on Linux. HTTP
uses the standard library.

## Commands

| Command | Does |
|---|---|
| `csu-ai login [--device-code] [--allow-plaintext-cache]` | Browser sign-in (auth code + PKCE, 5-minute timeout). Device code as fallback. |
| `csu-ai token` | Prints the token, nothing else. Never interactive. Errors on stderr, exit 1. |
| `csu-ai on` / `off` | Edit `~/.claude/settings.json` (or `$CLAUDE_CONFIG_DIR/settings.json`). |
| `csu-ai status` | Mode, sign-in, token life, gateway answer, conflict warnings. Never prints the token. |
| `csu-ai logout` | Removes the account from the MSAL cache. |
| `csu-ai config [--init]` | Shows effective configuration; `--init` writes `config.toml`. |
| `csu-ai desktop status` | Claude Desktop mode (`pro`, `gateway`, `other`, `unknown`), installed, version, running. |
| `csu-ai desktop on\|off [--restart]` | Switch Claude Desktop (see "Claude Desktop" below). |
| `csu-ai desktop export [--out PATH]` | Writes the Claude Desktop profile for manual import and prints the steps. |
| `csu-ai prepare-uninstall [--restart]` | Runs `off` and `desktop off` (removing our profile); exit 0 even when already off. For uninstallers. |
| `csu-ai statusline` | Internal. Claude Code status line. |

`--json` before the command (`csu-ai --json status`) prints one JSON object
on stdout (NDJSON events for `login`), with everything else on stderr. The
desktop app uses only this. The shapes and error codes are in
[docs/cli-json-contract.md](docs/cli-json-contract.md); change that file
first. `token` and `statusline` do not take `--json`.

## Configuration

File: `config.toml` in the csu-ai config directory, created by `csu-ai config --init`.

| OS | Directory |
|---|---|
| macOS | `~/Library/Application Support/csu-ai` |
| Windows | `%APPDATA%\csu-ai` |
| Linux | `$XDG_CONFIG_HOME/csu-ai` or `~/.config/csu-ai` |

`CSU_AI_CONFIG_DIR` overrides the directory. The same directory holds
`state.json` (what `on` changed), `balance_cache.json`, and, only in plaintext
mode, `msal_cache.bin`.

Settings come from three layers, lowest first:

1. `defaults.toml`, baked into release builds (next to the frozen executable
   or in its `_internal/` folder), or the file named by `CSU_AI_DEFAULTS_FILE`.
   Dev checkouts have none.
2. `config.toml`. A value that still holds a `REPLACE` placeholder, or is an
   empty string, counts as unset, so an old template cannot hide the release
   defaults. With a defaults file present, `config --init` writes every line
   commented out.
3. `CSU_AI_<KEY>` environment variables (lists are space separated).

`csu-ai --json config` reports which layer set each key.

| Key | Meaning | Shipped value |
|---|---|---|
| `tenant_id` | CSU Entra tenant **GUID** (not a domain name: MSAL records tokens under the GUID, so a domain would never match the cache) | placeholder |
| `client_id` | Public-client app registration | placeholder |
| `scopes` | Scopes to request. Do not list `openid`, `profile`, `offline_access` (MSAL adds them and rejects duplicates) | `api://<client>/access_as_user` placeholder |
| `token_type` | `access` requests an access token for `scopes`. `id` requests an ID token with the client ID as its audience. With `id` and empty `scopes`, the helper requests delegated Graph `User.Read` so MSAL also requests `offline_access` for refresh. | `access` |
| `gateway_url` | Base URL, becomes `ANTHROPIC_BASE_URL` | placeholder |
| `budget_url` | Optional full URL if balance is not at `<gateway_url>/me/budget` | empty |
| `haiku_model` | Becomes `ANTHROPIC_DEFAULT_HAIKU_MODEL`. Must be a name the gateway accepts. | `claude-haiku-5-5` |
| `allow_plaintext_cache` | Keep the sign-in in a `0600` file instead of the OS store | `false` |
| `desktop_bearer_token_type` | Token Claude Desktop sends to the gateway: `access_token` or `id_token` | `access_token` |
| `desktop_credential_kind` | Claude Desktop sign-in kind: `external-idp` (current Claude Desktop, which students must run) or `interactive` (deprecated; Desktop shows a warning) | `external-idp` |
| `desktop_banner_enabled` | Show a banner in Claude Desktop while it uses the CSU profile | `true` |
| `desktop_banner_text` | Banner text: one line, 1-200 characters | `You're using Claude through the CSU AI Gateway` |
| `desktop_banner_color` | Banner background, `#RRGGBB` (text is white) | `#1E4D2B` |
| `desktop_banner_link` | Optional `https://` link on the banner (no user name or password) | empty |
| `desktop_display_subtitle` | Optional subtitle under "CSU AI Gateway" in Claude Desktop, 1-60 characters | empty |

All "REPLACE" values must be set before `login`, `on`, `desktop on` or
`desktop export` will run. Invalid banner values stop `desktop on` and
`desktop export` with `not_configured`.

### Expected `/me/budget` response

The client calls the gateway with `Authorization: Bearer <token>` and reads
the response as follows.

| Status | Meaning | Shown as |
|---|---|---|
| 200, `"state": "ok"`, `remaining_usd` | OK | `$12.40 left` |
| 200, `"state": "exhausted"` | Budget used up | budget used up |
| 200, `"state": "no_allocation"` | No budget assigned to you | no budget assigned |
| 401 | Token rejected | run `csu-ai login` |
| 404 | Endpoint not built | balance unknown |
| timeout / connection error | Unreachable | `offline` |

The gateway answers 200 for every valid token, so 402 and 403 never mean budget
state. `on` and `csu-ai status` also ask `GET /v1/models` for the gateway's
current Haiku and pin `ANTHROPIC_DEFAULT_HAIKU_MODEL` to it; if that fails, the
configured `haiku_model` is used. `token` and `statusline` never call it.

To change the shape, edit `_parse_budget` in `gateway.py`.

## Credential storage

Default is the OS store through `msal-extensions`: macOS Keychain (service
`csu-ai`), Windows DPAPI, Linux Secret Service. On Linux, libsecret through
PyGObject (`gi`) is used when installed; otherwise (frozen builds, minimal
systems) the pure-Python `secretstorage` package talks to the same Secret
Service with the same schema name and attributes. If no keyring is running,
commands fail with a message instead of falling back.
`csu-ai login --allow-plaintext-cache` is the explicit opt-in; it writes
`allow_plaintext_cache = true` to `config.toml` so `token` (which gets no
flags from Claude Code) uses the same store.

## What `on` changes

| Key in `settings.json` | Value |
|---|---|
| `apiKeyHelper` | absolute path of `csu-ai`, plus `token` |
| `env.ANTHROPIC_BASE_URL` | `gateway_url` |
| `env.ANTHROPIC_DEFAULT_HAIKU_MODEL` | `haiku_model` |
| `statusLine` | `{"type": "command", "command": "<csu-ai> statusline"}` |

- The helper path is `CSU_AI_HELPER_PATH` when set (the desktop app passes its
  bundled sidecar), else the frozen executable, else the installed `csu-ai`.
  `on` refuses (`transient_path`) a path under `/Volumes/`, an AppImage mount
  (`/tmp/.mount_*`), a macOS App Translocation copy (`…/AppTranslocation/…`),
  a PyInstaller `_MEI*` folder or the OS temp folder.
- The helper path is quoted for the shell that runs it (`'…'` for sh, `"…"` for
  cmd), so paths with spaces such as `/Applications/CSU AI.app/…` work. `off`,
  `status` and a repointing `on` also recognise the command when another tool
  re-quoted it equivalently.
- URL and credential are always written together.
- A timestamped backup (`settings.json.csu-ai-backup-<time>`) is made before every write, and writes are atomic. A symlinked `settings.json` stays a symlink.
- `state.json` records, per key, the value `on` wrote and the prior value (or that there was none), plus the helper path. `off` restores exactly that. A key whose value no longer equals what `on` wrote is left alone with a message. `env` and the file itself are removed only if `on` created them and they are empty again.
- Running `on` again keeps the original prior values. This is how the app repoints the helper after it moves: `off` still restores the pre-CSU settings.
- Invalid JSON, or a non-object, is refused and nothing is written.
- `on` and `status` warn when something outranks the helper: `ANTHROPIC_AUTH_TOKEN` or `ANTHROPIC_API_KEY` (shell or settings `env`), a cloud-provider switch, or project `.claude/settings*.json` in the current folder that sets `apiKeyHelper` or `ANTHROPIC_BASE_URL`. With `--json` the current folder is not checked. The warning names the variable, never its value.

## Claude Desktop

Claude Desktop does not run `apiKeyHelper`. It signs in to the gateway itself
(browser SSO against CSU Entra) when its CSU profile is applied. The profile,
built from the configuration:

```json
{
  "deploymentDisplayName": "CSU AI Gateway",
  "inferenceProvider": "gateway",
  "inferenceGatewayBaseUrl": "https://gateway.example.edu",
  "inferenceCredentialKind": "external-idp",
  "inferenceGatewayOidc": {
    "clientId": "<client_id>",
    "issuer": "https://login.microsoftonline.com/<tenant_id>/v2.0",
    "bearerTokenType": "access_token",
    "scopes": "api://<gateway API application ID>/access_as_user"
  },
  "banner": {
    "enabled": true,
    "text": "You're using Claude through the CSU AI Gateway",
    "backgroundColor": "#1E4D2B",
    "textColor": "#FFFFFF"
  }
}
```

The gateway URL is written without `/v1` (Desktop adds `/v1/messages`). With
`desktop_bearer_token_type = "id_token"`, `offline_access` is added to the
scopes, because Desktop does not add it for explicit scopes. The profile holds
public configuration only. The `banner` key is Anthropic's documented
[banner](https://claude.com/docs/third-party/claude-desktop/configuration#banner);
it lives only in our profile, so it shows in gateway mode and disappears in
Claude Pro mode.

### The switch (`csu-ai desktop on` / `off`)

Claude Desktop keeps a local configuration library in
`Claude-3p/configLibrary/` (macOS `~/Library/Application Support`, Windows
`%LOCALAPPDATA%`, Linux `$XDG_CONFIG_HOME` or `~/.config`): `_meta.json` lists
the saved configurations and which one is applied, and each is `<id>.json`.
`deploymentMode` in `claude_desktop_config.json` picks Anthropic sign-in
(`"1p"`) or third-party inference (`"3p"`).

- `on` writes our profile as `configLibrary/<fixed id>.json` (adding
  `inferenceGatewayOidc.appendOfflineAccess: true`, which Desktop's own Import
  adds), registers it as "CSU AI Gateway" in `_meta.json`, applies it
  (`appliedId`), and sets `deploymentMode` to `"3p"` in both
  `Claude/claude_desktop_config.json` and `Claude-3p/claude_desktop_config.json`.
  Our keys are always rewritten from the current configuration, so an app
  update reaches the saved profile; keys Desktop or the student added stay.
- `off` sets `"1p"` in both, removes our entry, and puts back the configuration
  that was applied before `on` (if it still exists). Every other entry and key
  stays. When Desktop has not touched the files since `on`, they are restored
  byte for byte.
- Claude Desktop rewrites its files when it quits, so nothing is written while
  it runs. Without `--restart` a running Desktop gives `desktop_running`; with
  it, the CLI quits Desktop gracefully (macOS: AppleScript `quit`, then
  SIGTERM; Windows: `taskkill`, then `/F`; Linux: SIGTERM), waits up to 20 s,
  writes, and reopens it. The app asks the student before it passes
  `--restart`.
- Every write is backed up to `<csu-ai config dir>/claude-desktop-backups/`
  (last 10 kept, private to the user), is atomic, and is rolled back if a later
  file fails. A file in a shape we do not understand is refused with
  `desktop_format_unknown`; the app then points to the manual set-up.
- `status` reports `claude_desktop.mode`: `pro`, `gateway`, `other` (another
  third-party profile is applied, for example one imported by hand) or
  `unknown`, read from `Claude/claude_desktop_config.json`.

The file layout and the `_meta.json` edit follow
[cc-switch](https://github.com/farion1231/cc-switch) (MIT); see
[desktop/THIRD_PARTY_NOTICES.md](desktop/THIRD_PARTY_NOTICES.md).

### Manual fallback (`csu-ai desktop export`)

`csu-ai desktop export` writes the same profile to
`csu-ai-gateway-profile.json` in Downloads (or home). Import steps (from
Anthropic's
[in-app configuration](https://claude.com/docs/third-party/claude-desktop/in-app-configuration#set-up-a-device-without-mdm)
and [gateway SSO](https://claude.com/docs/third-party/claude-desktop/gateway#set-up-single-sign-on)
pages, read 2026-11-28): turn on Developer mode (macOS: Help > Troubleshooting
> Enable Developer Mode; Windows and Linux: the ☰ menu on the sign-in screen),
choose Developer > Configure Third-Party Inference…, then Import
configuration…, Apply Changes and Relaunch now. Desktop then opens the CSU
sign-in in the browser.

Entra setup for Desktop: the app registration must be a public client
("Mobile and desktop applications") with the redirect
`http://127.0.0.1/callback` (not `localhost`). The CLI's MSAL browser flow
uses the separate `http://localhost` redirect.

To confirm in the pilot: that Desktop picks up a profile written straight into
its configuration library (no Import) and keeps the CSU sign-in across
Pro → CSU → Pro → CSU, that the banner shows only in gateway mode, which of
the two `claude_desktop_config.json` files decides the launch mode (they can
disagree; `status` trusts `Claude/`), whether a signed macOS build gets an
Automation prompt for the AppleScript `quit` (else it falls back to SIGTERM),
whether MDM-managed configuration overrides the switch, and the Windows and
Linux process names and install paths used by `--restart`.

## Packaging the desktop sidecar

The desktop app bundles a frozen `csu-ai` (PyInstaller `--onedir`, console):

```bash
python3 packaging/pyinstaller/build_sidecar.py [--defaults defaults.toml]
```

It builds in its own venv (`build/sidecar-venv`, Python 3.13 via uv; the
project `.venv` is not touched), copies the bundle to
`desktop/src-tauri/resources/csu-ai-cli/` (git-ignored), and smoke-tests it
(`--help`, `--json config`, `--json status`, `token` timing).
`--defaults` bakes a `defaults.toml` with CSU's real values into the bundle;
see `packaging/pyinstaller/defaults.example.toml`.

Signing: on macOS, set `APPLE_SIGNING_IDENTITY` and the script signs every
nested Mach-O file deepest first, then the executable, with the hardened
runtime and `packaging/pyinstaller/entitlements.plist`. On Windows,
`WINDOWS_SIGN_COMMAND` (with a `{file}` placeholder) runs per `.exe`/`.dll`/
`.pyd`; the release workflow points it at Azure Artifact Signing
(`.github/scripts/sign-windows.ps1`). Neither path has been tested with a real
certificate yet. Releases: [docs/releasing.md](docs/releasing.md).

## Run the tests

```bash
uv sync --locked
uv run --locked pytest
uv run --locked ruff check .
uv run --locked ruff format --check .
```

## Install locally

```bash
uv tool install --from . csu-ai  # or: pipx install .
csu-ai config --init            # then edit config.toml
```

For development without installing: `uv run csu-ai ...` or `python -m csu_ai ...`.

## Hot-path measurement

`csu-ai token` with a valid cached token reads the credential store, checks
expiry (needs more than 5 minutes left, so the value outlives Claude Code's
5-minute cache of helper output) and prints. It builds no MSAL application and
makes no network call.

Measured 2026-11-20 on macOS (arm64, Python 3.12, uv tool install,
plaintext cache file, warm bytecode): **about 0.10 s wall** (`.venv/bin/python -c pass`
is 0.01-0.02 s). About 60 ms of that is `import msal_extensions`, which imports
`msal` and `requests` as a side effect (no connection is made). Windows is not
measured. To repeat: put a valid token in the cache, then
`python -X importtime -m csu_ai token` and `time csu-ai token`. The test
`test_hot_path_runs_fast_in_a_fresh_process` runs the same thing in a fresh
interpreter and prints the time (`pytest -s`).

Frozen sidecar, measured 2026-11-28 on macOS arm64 by `build_sidecar.py`
(Python 3.13, PyInstaller 6.22, plaintext cache, median of 5): **about 0.10 s**
with a cached token. Without a cache, `token` exits 1 after about 0.5 s,
most of it a network round trip in which MSAL asks Entra for the tenant's
metadata (with the smoke test's fake tenant that lookup fails, so the message
is the `not_configured` tenant one rather than "Not signed in").

## Verified against Anthropic's docs (2026-11-20)

| Question | Answer | Source |
|---|---|---|
| How is the `apiKeyHelper` value sent? | In **both** `Authorization: Bearer <value>` and `X-Api-Key: <value>`. | [settings-reference#apikeyhelper](https://code.claude.com/docs/en/settings-reference#apikeyhelper), [llm-gateway-connect#how-the-credential-variable-maps-to-a-header](https://code.claude.com/docs/en/llm-gateway-connect#how-the-credential-variable-maps-to-a-header) |
| How is the helper run? | Through the system shell: `/bin/sh` on macOS and Linux, `cmd` on Windows. Stdout must be the credential only; since v2.1.227 a banner or log line makes the helper fail. | settings-reference#apikeyhelper, [llm-gateway-connect#rotate-credentials-with-apikeyhelper](https://code.claude.com/docs/en/llm-gateway-connect#rotate-credentials-with-apikeyhelper), [errors#your-apikeyhelper-script-is-failing](https://code.claude.com/docs/en/errors#your-apikeyhelper-script-is-failing) |
| Refresh interval | Output cached 5 minutes by default; `CLAUDE_CODE_API_KEY_HELPER_TTL_MS` changes it ([env-vars](https://code.claude.com/docs/en/env-vars)). Also re-run on a `401` **or `403`** response, and (v2.1.246+) before a request when the cached output is a JWT that has expired. | settings-reference#apikeyhelper |
| Slow-helper warning | Over 10 seconds: a warning notice with the elapsed time in the prompt bar. | [authentication#credential-management](https://code.claude.com/docs/en/authentication#credential-management) |
| Failure behavior | Error, timeout or empty output: re-run and retry up to twice more, then "Your apiKeyHelper script is failing". `/login` does not help while the setting is present. | errors#your-apikeyhelper-script-is-failing |
| Which surfaces | CLI and wrappers including VS Code extension. Claude Desktop and cloud sessions do **not** call it. | authentication#credential-management |
| `statusLine` shape | `{"type": "command", "command": "...", "padding"?: n, "refreshInterval"?: seconds}`. Command gets session JSON on stdin; prints one or more lines; ANSI colors allowed. Re-run after each assistant message (300 ms debounce); an in-flight run is cancelled by the next trigger. | [statusline](https://code.claude.com/docs/en/statusline) |
| Settings precedence | Managed > command line `--settings` > project local > shared project > user (`~/.claude/settings.json`). `env` values in settings replace the shell's in most sessions. `CLAUDE_CONFIG_DIR` moves the user directory. | [settings#settings-precedence](https://code.claude.com/docs/en/settings#settings-precedence), [env-vars](https://code.claude.com/docs/en/env-vars) |
| Credential precedence | `ANTHROPIC_AUTH_TOKEN` > `ANTHROPIC_API_KEY` > `apiKeyHelper` > `CLAUDE_CODE_OAUTH_TOKEN` > ... > saved claude.ai login. | [authentication#authentication-precedence](https://code.claude.com/docs/en/authentication#authentication-precedence) |

## Next milestone

Run the pilot with the real CSU gateway URL, Entra client ID, tenant ID and
API scope baked into `defaults.toml`: switch Claude Desktop to the CSU
Gateway and confirm sign-in, billing and switching back to Claude Pro. Then cut the first release with the release workflow
(`.github/workflows/release.yml`, steps in [docs/releasing.md](docs/releasing.md)).

## Release testing

The planned downloads are for macOS, Windows, and Linux. Start with an
unmanaged device on each OS and a real CSU student account off campus.

- Run CLI sign-in and `on` → `off` → `on`. Verify that personal settings
  are restored and that Windows can run the helper from a path with spaces.
  On Linux, test with the desktop keyring and libsecret.
- Use the app's Claude Desktop switch Pro → CSU → Pro → CSU, with Desktop
  open and closed. Record which sign-ins survive, check the CSU display name
  and banner before sending a request, and that the banner is gone in Pro.
- Confirm streaming and token refresh in each CSU client. Verify that CSU
  requests debit the right allocation and personal requests do not.
- Confirm that the VS Code extension picks up the CLI configuration.
