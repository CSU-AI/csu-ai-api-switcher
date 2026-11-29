# Releasing the CSU AI desktop app

The release workflow (`.github/workflows/release.yml`) builds the desktop app,
with the frozen `csu-ai` CLI inside, on six GitHub-hosted runners and uploads
everything to a **draft** GitHub Release. Nothing is public until a maintainer
publishes the draft.

| Build | Runner | Bundles |
|---|---|---|
| macOS arm64 | `macos-15` | `.app` (updater), `.dmg` |
| macOS x64 | `macos-15-intel` | `.app` (updater), `.dmg` |
| Windows x64 | `windows-2022` | NSIS `-setup.exe` |
| Windows arm64 | `windows-11-arm` | NSIS `-setup.exe` |
| Linux x64 | `ubuntu-22.04` | `.deb`, `.rpm`, `.AppImage` |
| Linux arm64 | `ubuntu-22.04-arm` | `.deb`, `.rpm`, `.AppImage` |

Runner labels are from
<https://docs.github.com/en/actions/reference/runners/github-hosted-runners>
(checked 2026-11-28). Linux uses the oldest Ubuntu image per arch so the
packages run on glibc 2.35 and newer. Windows ships NSIS only: the MSI would
skip `hooks.nsh`, so uninstalling it would leave Claude Code pointing at a
deleted helper.

Each build job makes its own sidecar, because PyInstaller cannot
cross-compile: `build_sidecar.py` with Python 3.13 from uv. The one exception
is **Windows arm64**. `cryptography` (a dependency of `msal`) publishes no
`win_arm64` wheel, so that job builds the sidecar with x64 Python, and it runs
under Windows 11's x64 emulation. The app itself is native arm64. Switch the
job to native once a `win_arm64` wheel exists: set `sidecar_python` to `"3.13"`
and drop `sidecar_arch` in the matrix.

CI (`.github/workflows/ci.yml`) runs on every push and pull request: pytest
and ruff, then `pnpm build`, `cargo check` and `cargo test` on Linux and
macOS, then actionlint.

## Cut a release

1. Bump the version in all three files (the workflow fails if they differ):
   `desktop/src-tauri/tauri.conf.json`, `desktop/package.json`,
   `desktop/src-tauri/Cargo.toml`. Then run `cargo check` so `Cargo.lock`
   updates. Commit and merge to `main`.
2. Tag the merge commit and push the tag:
   `git tag v0.2.0 && git push origin v0.2.0`. The tag must be `v` plus the
   version in `tauri.conf.json`.
   Alternatively, run **Actions > Release > Run workflow** on a branch. The
   draft then targets that commit, and GitHub creates the tag when you
   publish.
3. The `prepare` job checks the variables, then creates the draft release
   `v<version>`, or reuses it if a draft already exists. A re-run uploads into
   the same draft. A version that is already published fails, so bump it.
4. Wait for all six `build` jobs. Each one warns when it built unsigned.
5. Check the draft:
   - Every asset in the table above is attached.
   - If the updater key is set, `latest.json` lists all six platforms:
     `darwin-aarch64`, `darwin-x86_64`, `windows-x86_64`, `windows-aarch64`,
     `linux-x86_64` and `linux-aarch64`. The jobs update this one file in
     parallel; if a platform is missing, re-run that job.
   - Install the app on at least one machine per OS (see "Release testing"
     in the README).
6. Edit the release notes and publish the draft. The updater endpoint
   `https://github.com/CSU-AI/csu-ai-api-switcher/releases/latest/download/latest.json`
   only sees published, non-prerelease releases.

## GitHub environment `release`

Every job runs in the `release` environment (Settings > Environments). Add
required reviewers there if a release should need approval. The table lists
names only. Never commit the values.

### Variables (required)

These are public values. They go into the sidecar's `defaults.toml`
(`.github/scripts/write_defaults.py`). The release fails at the start, naming
each one, if any is missing or malformed.

| Variable | Value |
|---|---|
| `CSU_TENANT_ID` | Entra tenant ID (GUID) |
| `CSU_CLIENT_ID` | Entra app (client) ID (GUID) |
| `CSU_SCOPES` | API scope(s), separated by spaces or commas, e.g. `api://<client-id>/access_as_user`. Do not list `openid`, `profile` or `offline_access`. |
| `CSU_GATEWAY_URL` | `https://` base URL of the CSU AI Gateway |

To test the generator locally:

```sh
CSU_TENANT_ID=11111111-1111-1111-1111-111111111111 \
CSU_CLIENT_ID=22222222-2222-2222-2222-222222222222 \
CSU_SCOPES=api://22222222-2222-2222-2222-222222222222/access_as_user \
CSU_GATEWAY_URL=https://gateway.example.invalid \
python3 .github/scripts/write_defaults.py /tmp/defaults.toml
python3 packaging/pyinstaller/build_sidecar.py --defaults /tmp/defaults.toml
```

### Updater (optional)

| Secret | Value |
|---|---|
| `TAURI_SIGNING_PRIVATE_KEY` | Private key from `pnpm tauri signer generate` (contents) |
| `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` | Its password, if you set one |

If the key is missing, the run turns off `createUpdaterArtifacts` and uploads
no `latest.json`. The installers still work, but that release cannot update
itself.

Generate the key once and keep the private key safe. Losing it means
installed apps can no longer verify updates.

```sh
cd desktop
pnpm tauri signer generate -w ~/.tauri/csu-ai.key
```

Store the private key file's contents (and the password) as the secrets
above. Then put the **public** key (`~/.tauri/csu-ai.key.pub`) in
`plugins.updater.pubkey` in `desktop/src-tauri/tauri.conf.json`, replacing the
`TODO(release)` placeholder, and commit it. The workflow refuses to build if
the private key is set while the pubkey is still a placeholder.

### macOS signing and notarization (optional)

| Secret | Value |
|---|---|
| `APPLE_CERTIFICATE` | Developer ID Application certificate, `.p12` exported from Keychain, base64 (`base64 -i cert.p12`) |
| `APPLE_CERTIFICATE_PASSWORD` | Password of that `.p12` |
| `APPLE_SIGNING_IDENTITY` | e.g. `Developer ID Application: Colorado State University (TEAMID)` |
| `APPLE_API_KEY` | App Store Connect API key: the `.p8` file's contents |
| `APPLE_API_KEY_ID` | That key's Key ID |
| `APPLE_API_ISSUER` | Issuer ID (shown above the keys list in App Store Connect) |

Flow:

1. The certificate goes into a temporary keychain.
2. `build_sidecar.py` signs every Mach-O in the sidecar (deepest first,
   hardened runtime, `packaging/pyinstaller/entitlements.plist`).
3. Tauri signs the app and, when the three `APPLE_API_*` secrets are set,
   notarizes it.

The workflow writes the `.p8` to a temp file and passes Tauri its own names:
`APPLE_API_KEY` = Key ID, `APPLE_API_KEY_PATH` = file.

If the certificate is missing, both macOS builds are unsigned.

### Windows signing: Azure Artifact Signing (optional)

| Kind | Name | Value |
|---|---|---|
| Secret | `AZURE_CLIENT_ID` | App registration (or managed identity) with a federated credential for this repo |
| Secret | `AZURE_TENANT_ID` | Its tenant |
| Secret | `AZURE_SUBSCRIPTION_ID` | Subscription holding the Artifact Signing account |
| Variable | `AZURE_SIGNING_ENDPOINT` | Regional endpoint, e.g. `https://wus2.codesigning.azure.net` (must match the account's region) |
| Variable | `AZURE_SIGNING_ACCOUNT` | Artifact Signing account name |
| Variable | `AZURE_SIGNING_PROFILE` | Certificate profile name |

Authentication uses GitHub OIDC, not a client secret:

- Add a federated credential to the Azure app for
  `repo:CSU-AI/csu-ai-api-switcher:environment:release`.
- Grant it the "Artifact Signing Certificate Profile Signer" role (called
  "Trusted Signing Certificate Profile Signer" before the rename) on the
  certificate profile.

How the files get signed:

1. `azure/login` signs the job in to Azure. The workflow downloads the
   `Microsoft.ArtifactSigning.Client` dlib and installs .NET 10 (x64).
2. One script, `.github/scripts/sign-windows.ps1`, signs one file with
   signtool and the dlib. The dlib's DefaultAzureCredential uses the Azure CLI
   session.
3. `build_sidecar.py` calls the script through `WINDOWS_SIGN_COMMAND`, once
   for every `.exe`/`.dll`/`.pyd` in the sidecar.
4. Tauri calls the same script through `bundle.windows.signCommand`. The
   workflow sets it in a CI-only config overlay, not in `tauri.conf.json`.
   Tauri runs it for the binaries it builds, including the app exe and the
   NSIS installer.

The installer is signed during `tauri build`, not afterwards, because the
updater's `.sig` covers the installer's bytes. A post-build signing step would
change those bytes and break updates.

Untested so far, because nothing is provisioned:

- The whole Azure path.
- On `windows-11-arm`, whether `azure/login` (it needs the Azure CLI on the
  image) and x64 signtool with the x64 dlib work under emulation. The
  upstream `azure/artifact-signing-action` does not support Windows on Arm,
  which is why the workflow calls signtool directly.

If the secrets or variables are missing, both Windows builds are unsigned and
SmartScreen warns on install.

Linux packages are not signed. When the updater key is set, its signature
covers the AppImage.

## Entra app registration

The sidecar (CLI) and Claude Desktop both sign in with the app registration
named by `CSU_CLIENT_ID`. It needs:

- **Platform "Mobile and desktop applications"** with both redirect URIs:
  - `http://localhost`: the CLI's MSAL browser flow (any port).
  - `http://127.0.0.1/callback`: Claude Desktop's gateway sign-in.
- **Allow public client flows: Yes** (Authentication > Advanced settings). The
  app has no client secret.
- **An exposed API scope** matching `CSU_SCOPES`, e.g.
  `api://<client-id>/access_as_user`. The gateway must accept tokens for it.
- **Admin consent** granted for the tenant (API permissions > Grant admin
  consent), so students are not asked to consent or blocked by the tenant's
  user-consent policy.

## Test an unsigned macOS build locally

Without Apple secrets the `.dmg` is unsigned, and Gatekeeper blocks it on
first launch:

1. Open the `.dmg` and drag **CSU AI** to Applications. Run it from there,
   not from the disk image.
2. In Applications, right-click (or Control-click) **CSU AI** > **Open**, then
   **Open** in the dialog. On macOS 15 and later, if no Open button appears,
   go to System Settings > Privacy & Security and click **Open Anyway**.
3. Alternatively, for a build you made yourself, clear the quarantine flag:
   `xattr -dr com.apple.quarantine "/Applications/CSU AI.app"`.

To build one locally without the updater key:

```sh
python3 packaging/pyinstaller/build_sidecar.py --defaults defaults.toml
cd desktop && pnpm install
pnpm tauri build --bundles app,dmg --config '{"bundle":{"createUpdaterArtifacts":false}}'
```
