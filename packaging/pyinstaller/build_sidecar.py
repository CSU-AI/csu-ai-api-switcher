"""Build the frozen csu-ai sidecar for the desktop app.

    python packaging/pyinstaller/build_sidecar.py [--defaults defaults.toml] [--python 3.13]

Steps:

1. Create a separate build venv (build/sidecar-venv) with the pinned Python and
   the `build` dependency group. The project's own .venv is not touched.
2. Run PyInstaller with csu_ai.spec (--onedir, console, no UPX).
3. Copy dist/csu-ai/ to desktop/src-tauri/resources/csu-ai-cli/.
4. Sign: macOS when APPLE_SIGNING_IDENTITY is set (nested Mach-O files deepest
   first, hardened runtime). Windows: runs WINDOWS_SIGN_COMMAND per .exe/.dll
   when it is set (a hook; nothing is signed by default).
5. Smoke test the copied binary (--help, --json config, --json status) in a
   throwaway config dir, and time `csu-ai token` against a fake cache.

Standard library only, so any Python 3.11+ can run it; uv must be on PATH.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "packaging" / "pyinstaller" / "csu_ai.spec"
ENTITLEMENTS = ROOT / "packaging" / "pyinstaller" / "entitlements.plist"
BUILD = ROOT / "build"
VENV = BUILD / "sidecar-venv"
DIST = BUILD / "sidecar-dist"
WORK = BUILD / "sidecar-work"
DEFAULT_OUT = ROOT / "desktop" / "src-tauri" / "resources" / "csu-ai-cli"
EXE_NAME = "csu-ai.exe" if sys.platform.startswith("win") else "csu-ai"

# PyInstaller lags new CPython releases; the machine default may be too new.
DEFAULT_PYTHON = "3.13"

MACHO_MAGICS = {
    bytes.fromhex(m) for m in ("feedface", "feedfacf", "cefaedfe", "cffaedfe", "cafebabe")
}

FAKE_TENANT = "11111111-1111-1111-1111-111111111111"
FAKE_CLIENT = "22222222-2222-2222-2222-222222222222"
FAKE_TOKEN = "FAKE-TOKEN-for-timing-only"


def log(message: str) -> None:
    print(f"[build_sidecar] {message}", flush=True)


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    log("$ " + shlex.join(str(c) for c in cmd))
    return subprocess.run(cmd, check=True, **kwargs)


def venv_bin(name: str) -> Path:
    if sys.platform.startswith("win"):
        return VENV / "Scripts" / f"{name}.exe"
    return VENV / "bin" / name


# --------------------------------------------------------------------------
# Build
# --------------------------------------------------------------------------


def build(python: str, defaults: Path | None) -> Path:
    env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(VENV)}
    run(
        [
            "uv",
            "sync",
            "--locked",
            "--python",
            python,
            "--no-default-groups",
            "--group",
            "build",
            "--no-editable",
            # Same version number, new code: always rebuild the project wheel.
            "--reinstall-package",
            "csu-ai",
        ],
        cwd=ROOT,
        env=env,
    )
    build_env = dict(os.environ)
    build_env.pop("CSU_AI_BUILD_DEFAULTS", None)
    if defaults is not None:
        # PyInstaller keeps the source file name; the app looks for defaults.toml.
        stage = BUILD / "sidecar-defaults"
        stage.mkdir(parents=True, exist_ok=True)
        staged = stage / "defaults.toml"
        shutil.copyfile(defaults, staged)
        build_env["CSU_AI_BUILD_DEFAULTS"] = str(staged)
    run(
        [
            str(venv_bin("pyinstaller")),
            "--noconfirm",
            "--clean",
            "--distpath",
            str(DIST),
            "--workpath",
            str(WORK),
            str(SPEC),
        ],
        cwd=ROOT,
        env=build_env,
    )
    bundle = DIST / "csu-ai"
    if not (bundle / EXE_NAME).exists():
        raise SystemExit(f"PyInstaller did not produce {bundle / EXE_NAME}")
    return bundle


# Tracked placeholder that keeps the (otherwise git-ignored) resource dir in git.
KEEP = {".gitkeep"}


def copy_bundle(bundle: Path, out: Path) -> Path:
    if out.exists():
        # Empty the dir but keep tracked placeholders (.gitkeep), so a build
        # never shows up as a deleted file in `git status`.
        for child in out.iterdir():
            if child.name in KEEP:
                continue
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
    out.mkdir(parents=True, exist_ok=True)
    shutil.copytree(bundle, out, symlinks=True, dirs_exist_ok=True)
    log(f"copied {bundle} -> {out}")
    return out


# --------------------------------------------------------------------------
# Signing
# --------------------------------------------------------------------------


def is_macho(path: Path) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    try:
        with path.open("rb") as handle:
            return handle.read(4) in MACHO_MAGICS
    except OSError:
        return False


def sign_macos(out: Path, identity: str) -> None:
    """Sign every nested Mach-O (deepest first), then the main executable."""
    main_exe = out / EXE_NAME
    nested = [p for p in out.rglob("*") if p != main_exe and is_macho(p)]
    nested.sort(key=lambda p: len(p.relative_to(out).parts), reverse=True)
    base = [
        "codesign",
        "--force",
        "--timestamp",
        "--options",
        "runtime",
        "--sign",
        identity,
    ]
    for path in nested:
        run([*base, str(path)])
    run([*base, "--entitlements", str(ENTITLEMENTS), str(main_exe)])
    run(["codesign", "--verify", "--strict", "--verbose=2", str(main_exe)])
    log(f"signed {len(nested) + 1} Mach-O files with hardened runtime")


def sign_windows_hook(out: Path, command: str) -> None:
    """Run WINDOWS_SIGN_COMMAND (with {file} placeholder) on each .exe/.dll/.pyd."""
    targets = [p for p in out.rglob("*") if p.suffix.lower() in {".exe", ".dll", ".pyd"}]
    for path in targets:
        argv = [part.replace("{file}", str(path)) for part in shlex.split(command, posix=False)]
        if not any(str(path) in part for part in argv):
            argv.append(str(path))
        run(argv)
    log(f"ran the Windows signing hook on {len(targets)} files")


def sign(out: Path) -> str:
    if sys.platform == "darwin":
        identity = os.environ.get("APPLE_SIGNING_IDENTITY")
        if identity:
            sign_macos(out, identity)
            return "macOS: signed"
        return "macOS: not signed (APPLE_SIGNING_IDENTITY not set)"
    if sys.platform.startswith("win"):
        command = os.environ.get("WINDOWS_SIGN_COMMAND")
        if command:
            sign_windows_hook(out, command)
            return "Windows: signing hook ran"
        return "Windows: not signed (WINDOWS_SIGN_COMMAND not set)"
    return "Linux: no signing"


# --------------------------------------------------------------------------
# Smoke test and timing
# --------------------------------------------------------------------------


def _fake_cache(expires_in: float = 3600) -> str:
    now = time.time()
    scope = f"api://{FAKE_CLIENT}/access_as_user"
    return json.dumps(
        {
            "Account": {"a": {"username": "timing@example.invalid"}},
            "AccessToken": {
                "k": {
                    "client_id": FAKE_CLIENT,
                    "realm": FAKE_TENANT,
                    "target": scope + " openid profile",
                    "secret": FAKE_TOKEN,
                    "expires_on": str(int(now + expires_in)),
                }
            },
            "IdToken": {},
        }
    )


def _isolated_env(base: Path) -> dict[str, str]:
    env = {
        k: v for k, v in os.environ.items() if not k.startswith(("CSU_AI_", "CLAUDE_CONFIG_DIR"))
    }
    env.update(
        {
            "CSU_AI_CONFIG_DIR": str(base / "csu-ai"),
            "CLAUDE_CONFIG_DIR": str(base / "claude"),
            "CSU_AI_TENANT_ID": FAKE_TENANT,
            "CSU_AI_CLIENT_ID": FAKE_CLIENT,
            "CSU_AI_SCOPES": f"api://{FAKE_CLIENT}/access_as_user",
            "CSU_AI_ALLOW_PLAINTEXT_CACHE": "true",
        }
    )
    return env


def _median_ms(cmd: list[str], env: dict[str, str], runs: int = 5) -> tuple[float, str, str, int]:
    subprocess.run(cmd, env=env, capture_output=True)  # warm the file cache
    times = []
    done = None
    for _ in range(runs):
        started = time.perf_counter()
        done = subprocess.run(cmd, env=env, capture_output=True, text=True)
        times.append((time.perf_counter() - started) * 1000)
    assert done is not None
    return statistics.median(times), done.stdout, done.stderr, done.returncode


def smoke(out: Path) -> dict:
    exe = str(out / EXE_NAME)
    report: dict = {}
    with tempfile.TemporaryDirectory(prefix="csu-ai-smoke-") as tmp:
        base = Path(tmp)
        env = _isolated_env(base)

        done = subprocess.run([exe, "--help"], env=env, capture_output=True, text=True)
        if done.returncode != 0 or "csu-ai" not in done.stdout:
            raise SystemExit(f"--help failed: {done.returncode}\n{done.stderr}")
        report["help"] = "ok"

        for command in (["--json", "config"], ["--json", "status"]):
            done = subprocess.run([exe, *command], env=env, capture_output=True, text=True)
            lines = done.stdout.splitlines()
            if len(lines) != 1:
                raise SystemExit(f"{command} printed {len(lines)} lines:\n{done.stdout}")
            body = json.loads(lines[0])
            report[" ".join(command)] = body
            if command[-1] == "config" and not body.get("ok"):
                raise SystemExit(f"{command} failed: {body}")

        # Hot path: valid token in a plaintext cache file.
        cache = base / "csu-ai" / "msal_cache.bin"
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(_fake_cache(), encoding="utf-8")
        ms, stdout, stderr, code = _median_ms([exe, "token"], env)
        if code != 0 or stdout != FAKE_TOKEN + "\n":
            raise SystemExit(f"token hot path failed ({code}): {stderr}")
        report["token_cached_ms"] = round(ms)

        # Absent cache: the not-signed-in error path. This builds the MSAL app,
        # which asks login.microsoftonline.com for the tenant's metadata, so the
        # number includes a network round trip (and a fake tenant fails there).
        cache.unlink()
        ms, stdout, stderr, code = _median_ms([exe, "token"], env)
        if code != 1 or stdout:
            raise SystemExit(f"token without cache should fail cleanly ({code}): {stdout!r}")
        # Pass a defaults check back to the caller when a defaults file was baked in.
        done = subprocess.run(
            [exe, "--json", "config"],
            env={k: v for k, v in env.items() if not k.startswith("CSU_AI_") or k.endswith("_DIR")},
            capture_output=True,
            text=True,
        )
        report["config_without_env"] = json.loads(done.stdout)
        report["token_absent_cache_ms"] = round(ms)
        report["token_absent_cache_stderr"] = stderr.strip()
    return report


# --------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--defaults", type=Path, help="defaults.toml to bake into the bundle")
    parser.add_argument("--python", default=DEFAULT_PYTHON, help="build Python (uv request)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="where to copy the bundle")
    parser.add_argument("--skip-build", action="store_true", help="reuse build/sidecar-dist")
    parser.add_argument("--skip-smoke", action="store_true")
    args = parser.parse_args()

    if args.defaults is not None and not args.defaults.is_file():
        parser.error(f"--defaults {args.defaults} does not exist")
    if args.defaults is not None:
        import tomllib

        tomllib.loads(args.defaults.read_text(encoding="utf-8"))  # fail early on bad TOML

    bundle = DIST / "csu-ai" if args.skip_build else build(args.python, args.defaults)
    out = copy_bundle(bundle, args.out.resolve())
    signing = sign(out)
    log(signing)
    if not args.skip_smoke:
        report = smoke(out)
        log("smoke: --help ok, --json config ok, --json status parsed")
        log(f"status: {json.dumps(report['--json status'])}")
        log(f"token (cached, median of 5): {report['token_cached_ms']} ms")
        log(f"token (no cache, median of 5): {report['token_absent_cache_ms']} ms")
        log(f"token (no cache) said: {report['token_absent_cache_stderr']}")
        sources = report["config_without_env"].get("data", {}).get("sources", {})
        log(f"config sources without CSU_AI_* env: {json.dumps(sources)}")
        if args.defaults is not None and sources.get("gateway_url") != "defaults":
            raise SystemExit("defaults.toml was baked in but the frozen build did not read it")
    size = sum(p.stat().st_size for p in out.rglob("*") if p.is_file() and not p.is_symlink())
    log(f"bundle: {out} ({size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
