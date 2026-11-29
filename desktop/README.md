# CSU AI desktop app

Tauri 2 shell around the `csu-ai` CLI. Students install this; most never see
the CLI. The app never imports Python: it runs the bundled `csu-ai` executable
with `--json` and parses stdout per [`docs/cli-json-contract.md`](../docs/cli-json-contract.md).
All edits to `~/.claude/settings.json` and to Claude Desktop's files belong to
the CLI.

Window, top to bottom: the **CSU AI balance** (largest thing on screen) →
**1. Sign in** → **2. Claude Desktop**: a two-way switch **Claude Pro | CSU
Gateway** from `status.claude_desktop` (`desktop on/off`). If Claude Desktop
is running the app asks first ("Claude Desktop will quit and reopen… save
your work") and only then passes `--restart`; a `desktop_running` answer
(it was opened since the last status) asks and retries the same way. Errors
show in the card with a **Set up manually** link that opens **Advanced: set
up manually** (the `desktop export` flow) → **3. Claude Code** (optional
on/off switch). The tray menu has a Claude Desktop item; it opens the window
and runs the same switch, so the confirmation still appears.

## Layout

| Path | Job |
|---|---|
| `index.html`, `src/main.ts`, `src/styles.css` | UI (plain TypeScript, ~380×520 window). |
| `src/contract.ts` | TypeScript types for the JSON contract. |
| `src-tauri/src/sidecar.rs` | Find the CLI, run it, parse envelopes, stream login NDJSON. |
| `src-tauri/src/commands.rs` | Tauri commands: `status`, `turn_on`, `turn_off`, `login`, `cancel_login`, `logout`, `prepare_uninstall(restart)`, `desktop_switch(gateway, restart)`, `desktop_profile` (`desktop export`). Startup repoint. |
| `src-tauri/src/tray.rs` | Tray / menu-bar icon and menu. |
| `src-tauri/resources/csu-ai-cli/` | PyInstaller `--onedir` output goes here (gitignored; CI fills it). |
| `src-tauri/windows/hooks.nsh` | Windows uninstall hook: `csu-ai.exe --json prepare-uninstall` before files are removed. |
| `src-tauri/entitlements.plist` | macOS hardened-runtime entitlements for the Python sidecar. |
| `fixtures/` | Mock CLI output for UI work without the real CLI. `desktop <sub>` reads `desktop-<sub>.json`; the mock remembers `desktop on/off` so status follows the switch. `status.json` has Claude Desktop running, so the restart prompt shows. Error paths: copy `desktop-on-format-unknown.json` over `desktop-on.json`, or `desktop-export-not-configured.json` over `desktop-export.json`. |
| `THIRD_PARTY_NOTICES.md` | cc-switch MIT notice (Claude Desktop config-library layout). |
| `icons-src/` | Placeholder icon generator (`make_icons.py`) and its 1024px source. |

## How the CLI is found

1. `CSU_AI_MOCK_DIR=<dir>` (debug builds only): answers from `<dir>/<command>.json`
   (`<dir>/desktop-<sub>.json` for `desktop <sub>`) and `<dir>/login.ndjson`.
2. Bundled: `<resource dir>/csu-ai-cli/csu-ai(.exe)`. The app passes
   `CSU_AI_HELPER_PATH=<that path>` on every call so `on` writes a stable path
   into Claude Code's settings.
   - Linux AppImage: the mount path changes every launch, so the dir is first
     copied to `~/.local/share/csu-ai/cli/<version>/` (or `$XDG_DATA_HOME/...`)
     and that copy is used.
3. Dev fallback: `uv run --project <repo root> csu-ai` (repo root fixed at
   compile time). No `CSU_AI_HELPER_PATH` is passed and the startup repoint is
   skipped. A release build with no bundled CLI also lands here, so CI must
   always fill `resources/csu-ai-cli/`.

On startup the app runs `status`; if mode is `csu` and `helper_path` differs
from the current bundled path (app moved or updated), it runs `on` again.

## Develop

Prerequisites: Rust (stable), Node 20+, pnpm, and for the dev fallback `uv`.
Linux also needs `libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev`.

```sh
cd desktop
pnpm install
pnpm tauri dev                                   # real CLI via `uv run csu-ai`
CSU_AI_MOCK_DIR=$PWD/fixtures pnpm tauri dev      # mock CLI output
cd src-tauri && cargo test                       # envelope / tray-line tests
```

Startup logs (`[csu-ai] ...`) go to the terminal running `pnpm tauri dev`.

Icons: `python3 icons-src/make_icons.py && pnpm tauri icon icons-src/app-icon.png`
(then delete `src-tauri/icons/android` and `src-tauri/icons/ios`). The tray icon
`src-tauri/icons/tray-template.png` is a black-on-transparent macOS template image.

## Build

Put the CLI onedir in `src-tauri/resources/csu-ai-cli/` first (the other
worker's PyInstaller step), then:

```sh
pnpm tauri build                       # all bundles for this OS
pnpm tauri build --bundles app         # macOS .app only
```

`createUpdaterArtifacts` is on, so a full build needs the updater signing key
(below). For a local unsigned test build, turn it off:

```sh
pnpm tauri build --bundles app --config '{"bundle":{"createUpdaterArtifacts":false}}'
```

Targets: macOS (`app`, `dmg`; minimum 12.0), Windows (NSIS, per-user install),
Linux (`deb`, `rpm`, `appimage`). No Flatpak. Build arm64 and x64 on matching
runners (or `--target`).

## Signing and release (CI only, nothing secret in the repo)

| What | Where it plugs in |
|---|---|
| Updater key | `TAURI_SIGNING_PRIVATE_KEY`, `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` env. Generate once with `pnpm tauri signer generate`, keep the private key in CI secrets, and put the **public** key in `plugins.updater.pubkey` in `tauri.conf.json` (currently `REPLACE_WITH_TAURI_UPDATER_PUBLIC_KEY`). |
| Updater endpoint | `plugins.updater.endpoints`: GitHub Releases `latest.json` (replace `REPLACE_OWNER`). |
| macOS signing | `APPLE_CERTIFICATE` (base64 .p12), `APPLE_CERTIFICATE_PASSWORD`, `APPLE_SIGNING_IDENTITY`. Sign every nested `.dylib`/`.so` and the `csu-ai` executable in `Contents/Resources/csu-ai-cli/` with the hardened runtime and `entitlements.plist` **before** the app bundle is signed, or notarization fails. |
| macOS notarization | `APPLE_ID`, `APPLE_PASSWORD` (app-specific), `APPLE_TEAM_ID` — or `APPLE_API_KEY`, `APPLE_API_ISSUER`, `APPLE_API_KEY_PATH`. |
| Windows signing | Not in `tauri.conf.json`. CI passes an overlay: `pnpm tauri build --config src-tauri/tauri.windows-ci.conf.json` containing `{"bundle":{"windows":{"signCommand":"<your signer> %1"}}}` (e.g. `trusted-signing-cli` or `signtool`, credentials from CI env). Sign `csu-ai-cli\csu-ai.exe` too. |
| Linux | AppImage/deb/rpm are unsigned; the updater signature covers the AppImage. |

## Platform notes

- **Tray**: macOS menu bar (template icon, menu on left click), Windows
  notification area (left click opens the window), Linux AppIndicator (menu
  only). Stock GNOME hides tray icons, so the window is always reachable:
  it opens at every launch, relaunching from the app menu focuses the running
  instance (single-instance plugin), and closing hides to the tray only when
  a tray icon was created.
- **Start at login** is off by default and only changes when the student flips
  the toggle (macOS LaunchAgent, Windows Run key, Linux autostart .desktop).
- **Windows uninstall** runs `prepare-uninstall` first so Claude Code is not
  left pointing at a deleted helper and Claude Desktop goes back to Claude Pro
  without our profile. It never passes `--restart`: if Claude Desktop is open,
  the Desktop part is skipped (exit code still 0). Skipped in updater mode
  (`/UPDATE`).
- **Claude Desktop** must be the latest release; the card shows the version
  found (`status.claude_desktop.version`) but does not enforce it.
- **macOS App Translocation**: an app opened straight from Downloads runs from
  a random temp path; the CLI refuses `on` with `transient_path` and the UI asks
  the student to move the app to Applications.
