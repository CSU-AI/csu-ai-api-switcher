# CSU AI API Switcher

`csu-ai` signs users in with CSU Entra and switches Claude Code between the
CSU AI Gateway and their personal Claude login. The VS Code extension can use
the same Claude Code settings. Claude Desktop has its own profile import and
sign-in. This repository contains the client, extracted from
`clients/csu-ai` on the gateway repository's `allotment-design` branch.

The Python package is ready for local development with Python 3.11 or later.
The tests mock MSAL and gateway calls. Live sign-in, billing, and switching
are still pilot acceptance tests.

## Next milestone

Test a Claude Desktop export with the real CSU gateway URL, Entra client ID,
tenant ID, and API scope. Then add a `csu-ai desktop` command that saves the
tested profile and shows the import steps. Use Desktop's built-in account
switching so students can return to personal Pro from the same installation.
Package downloads for macOS, Windows, and Linux after device testing.

- [Developer guide](#developer-guide)
- [Claude Desktop pilot](#claude-desktop-pilot)
- [Release testing](#release-testing)
- [Student guide (draft)](#student-guide-draft)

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
| `src/csu_ai/cli.py` | Commands. `token` and `statusline` skip argparse for speed. |
| `src/csu_ai/config.py` | Paths, `config.toml`, `CSU_AI_*` overrides, placeholders. |
| `src/csu_ai/auth.py` | Credential store, hot-path cache read, MSAL login/silent refresh/logout. |
| `src/csu_ai/claude_settings.py` | `on` / `off`: edit `settings.json`, backups, state file, conflict warnings. |
| `src/csu_ai/gateway.py` | `GET /me/budget`: status-code mapping (pure function) and the HTTP call. |
| `src/csu_ai/statusline.py` | Status line text, 60-second balance cache. |
| `tests/` | pytest. No network, MSAL mocked. |

Dependencies: `msal`, `msal-extensions`. HTTP uses the standard library.

## Commands

| Command | Does |
|---|---|
| `csu-ai login [--device-code] [--allow-plaintext-cache]` | Browser sign-in (auth code + PKCE). Device code as fallback. |
| `csu-ai token` | Prints the token, nothing else. Never interactive. Errors on stderr, exit 1. |
| `csu-ai on` / `off` | Edit `~/.claude/settings.json` (or `$CLAUDE_CONFIG_DIR/settings.json`). |
| `csu-ai status` | Mode, sign-in, token life, gateway answer, conflict warnings. Never prints the token. |
| `csu-ai logout` | Removes the account from the MSAL cache. |
| `csu-ai config [--init]` | Shows effective configuration; `--init` writes `config.toml`. |
| `csu-ai statusline` | Internal. Claude Code status line. |

## Configuration

File: `config.toml` in the csu-ai config directory, created by `csu-ai config --init`.

| OS | Directory |
|---|---|
| macOS | `~/Library/Application Support/csu-ai` |
| Windows | `%APPDATA%\csu-ai` |
| Linux | `$XDG_CONFIG_HOME/csu-ai` or `~/.config/csu-ai` |

`CSU_AI_CONFIG_DIR` overrides the directory. Every key can be overridden by
`CSU_AI_<KEY>` (lists are space separated). The same directory holds
`state.json` (what `on` changed), `balance_cache.json`, and, only in plaintext
mode, `msal_cache.bin`.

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

All "REPLACE" values must be set before `login` or `on` will run.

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

To change the shape, edit `_parse_balance` in `gateway.py`.

## Credential storage

Default is the OS store through `msal-extensions`: macOS Keychain (service
`csu-ai`), Windows DPAPI, Linux libsecret. If the Linux store is unavailable
(no `gi` module, no keyring daemon), commands fail with a message instead of
falling back. `csu-ai login --allow-plaintext-cache` is the explicit opt-in; it
writes `allow_plaintext_cache = true` to `config.toml` so `token` (which gets no
flags from Claude Code) uses the same store.

## What `on` changes

| Key in `settings.json` | Value |
|---|---|
| `apiKeyHelper` | absolute path of `csu-ai`, plus `token` |
| `env.ANTHROPIC_BASE_URL` | `gateway_url` |
| `env.ANTHROPIC_DEFAULT_HAIKU_MODEL` | `haiku_model` |
| `statusLine` | `{"type": "command", "command": "<csu-ai> statusline"}` |

- URL and credential are always written together.
- A timestamped backup (`settings.json.csu-ai-backup-<time>`) is made before every write, and writes are atomic. A symlinked `settings.json` stays a symlink.
- `state.json` records, per key, the value `on` wrote and the prior value (or that there was none). `off` restores exactly that. A key whose value no longer equals what `on` wrote is left alone with a message. `env` and the file itself are removed only if `on` created them and they are empty again.
- Running `on` twice keeps the original prior values.
- Invalid JSON, or a non-object, is refused and nothing is written.
- `on` and `status` warn when something outranks the helper: `ANTHROPIC_AUTH_TOKEN` or `ANTHROPIC_API_KEY` (shell or settings `env`), a cloud-provider switch, or project `.claude/settings*.json` in the current folder that sets `apiKeyHelper` or `ANTHROPIC_BASE_URL`. The warning names the variable, never its value.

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

## Claude Desktop pilot

Use the in-app configuration editor to set up Gateway with Interactive
sign-in, then export the profile as JSON. Use the gateway URL without
`/v1`, the CSU SSO client ID, the CSU Entra issuer, and the gateway API
scope. For the access-token pilot, set `bearerTokenType` to `access_token`
and verify that the gateway accepts the resulting audience. Register the
Desktop browser redirect `http://127.0.0.1/callback` in Entra. The CLI's
MSAL browser flow uses the separate `http://localhost` redirect.

The exported profile should include these settings with the pilot values.

```json
{
  "deploymentDisplayName": "CSU AI Gateway",
  "inferenceProvider": "gateway",
  "inferenceGatewayBaseUrl": "https://gateway.example.edu",
  "inferenceCredentialKind": "interactive",
  "inferenceGatewayOidc": {
    "clientId": "<CSU SSO client ID>",
    "issuer": "https://login.microsoftonline.com/<CSU tenant ID>/v2.0",
    "bearerTokenType": "access_token",
    "scopes": "api://<gateway API application ID>/access_as_user"
  }
}
```

Give the profile the display name `CSU AI Gateway` and leave the deployment
mode chooser available so students can return to their personal account.
The file contains public configuration only. Sign-in and profile import
take place in Claude Desktop. See [Anthropic's gateway SSO setup](https://claude.com/docs/third-party/claude-desktop/gateway#set-up-single-sign-on)
and [JSON import instructions](https://claude.com/docs/third-party/claude-desktop/in-app-configuration#set-up-a-device-without-mdm).

## Release testing

The planned downloads are for macOS, Windows, and Linux. Start with an
unmanaged device on each OS and a real CSU student account off campus.

- Run CLI sign-in and `on` → `off` → `on`. Verify that personal settings
  are restored and that Windows can run the helper from a path with spaces.
  On Linux, test with the desktop keyring and libsecret.
- Import the Desktop profile and switch Pro → CSU → Pro → CSU. Record which
  sign-ins survive and check the CSU display name before sending a request.
- Confirm streaming and token refresh in each CSU client. Verify that CSU
  requests debit the right allocation and personal requests do not.
- Confirm that the VS Code extension picks up the CLI configuration.

---

# Student guide (draft)

> Draft for review. Placeholders in `<angle brackets>`. Test it on a student who
> has not seen it before it ships.

## Using Claude Code with your CSU AI budget

Your class gets a dollar budget for Claude. This page connects Claude Code (in a
terminal or in VS Code) to it, and shows how to go back to your own Claude
account. Your personal subscription is never touched.

### 1. Install

1. [Install uv](https://docs.astral.sh/uv/getting-started/installation/).
2. In a terminal: `uv tool install <CSU download location of csu-ai>`
3. Check it: `csu-ai --help`

*VS Code extension:* after `csu-ai on`, add `"claudeCode.disableLoginPrompt": true`
to your VS Code settings so the extension does not ask for an Anthropic sign-in.
Confirm the panel works with CSU sign-in during release testing.

*Claude Desktop:* Use the [Desktop profile import](#claude-desktop-pilot) and
sign in with your CSU account.

### 2. Sign in

```
csu-ai login
```

A browser opens. Sign in with your CSU account. No browser on this machine?
`csu-ai login --device-code`. Then:

```
csu-ai on
```

Restart any open Claude Code sessions.

### 3. How to tell CSU from personal

- **CSU is active:** the bottom of Claude Code shows a green
  `CSU AI GATEWAY · $12.40 left`. In VS Code the same line may not appear; run
  `csu-ai status` instead.
- **Personal is active:** no CSU line, and `csu-ai status` says "Personal".
- In Claude Code, `/status` shows the base URL and credential source.

Only work done while CSU is active counts toward your class budget.

### 4. How to switch

- To your personal Claude account: `csu-ai off`, then restart Claude Code.
- Back to CSU: `csu-ai on`.

Do not use `/login` to switch: while CSU is on it has no effect. `csu-ai off`
puts your settings back exactly as they were.

### 5. Where to see your balance

The status line, `csu-ai status`, or your usage page at <portal URL>.

### 6. What does not work on the CSU gateway

Remote Control, cloud sessions, voice dictation, claude.ai connectors, and plan
usage bars are not available. Some web or server-side tools may not work either
(to be confirmed).

Claude Code still sends some background traffic outside the gateway to Anthropic
and other services (version checks, telemetry, release notes). Confirm the
pilot's background traffic settings before publishing the student guide.

If you also have `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN` set in your
shell, remove it first (`unset ANTHROPIC_API_KEY`); it would be sent instead of
your CSU sign-in. `csu-ai status` warns if it finds one.

### 7. Who to ask

<CS support contact / course instructor / office hours>.
Include the output of `csu-ai status` (it never contains your token).
