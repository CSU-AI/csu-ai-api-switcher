# Sign one file with Azure Artifact Signing (signtool + the Artifact Signing dlib).
#
#   pwsh -NoProfile -File .github/scripts/sign-windows.ps1 <file>
#
# Called once per file by:
#   - packaging/pyinstaller/build_sidecar.py (WINDOWS_SIGN_COMMAND hook) for the
#     sidecar's .exe/.dll/.pyd files, and
#   - Tauri's bundle.windows.signCommand for the app exe and the NSIS installer,
#     so the updater .sig is computed over the already-signed installer.
#
# Expects the release workflow's "Prepare Windows signing" step to have set:
#   SIGNTOOL_PATH   x64 signtool.exe from the Windows SDK
#   SIGN_DLIB_PATH  bin\x64\Azure.CodeSigning.Dlib.dll (Microsoft.ArtifactSigning.Client)
#   SIGN_METADATA   metadata.json (Endpoint, CodeSigningAccountName, CertificateProfileName)
# Authentication: the dlib uses DefaultAzureCredential, which picks up the
# Azure CLI session created by azure/login (GitHub OIDC). No client secret.
param([Parameter(Mandatory = $true)][string]$File)

$ErrorActionPreference = 'Stop'

foreach ($name in 'SIGNTOOL_PATH', 'SIGN_DLIB_PATH', 'SIGN_METADATA') {
    if (-not [Environment]::GetEnvironmentVariable($name)) {
        throw "$name is not set; run the 'Prepare Windows signing' step first"
    }
}
if (-not (Test-Path -LiteralPath $File)) { throw "no such file: $File" }

$attempts = 3
for ($i = 1; $i -le $attempts; $i++) {
    & $env:SIGNTOOL_PATH sign /v /fd SHA256 `
        /tr 'http://timestamp.acs.microsoft.com' /td SHA256 `
        /dlib $env:SIGN_DLIB_PATH /dmdf $env:SIGN_METADATA `
        $File
    if ($LASTEXITCODE -eq 0) { exit 0 }
    Write-Warning "signtool failed on $File (exit $LASTEXITCODE), attempt $i of $attempts"
    Start-Sleep -Seconds (5 * $i)
}
throw "could not sign $File"
