//! Locate and run the `csu-ai` CLI. See docs/cli-json-contract.md.
//!
//! Resolution order:
//! 1. `CSU_AI_MOCK_DIR` (debug builds only): answer from fixture files.
//! 2. Bundled PyInstaller onedir at `<resource_dir>/csu-ai-cli/csu-ai(.exe)`.
//!    On a Linux AppImage the dir is first copied to
//!    `~/.local/share/csu-ai/cli/<version>/` because the AppImage mount path
//!    changes on every launch.
//! 3. Dev fallback: `uv run --project <repo root> csu-ai`.

use std::ffi::OsString;
use std::io::{BufRead, BufReader, Read};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;

use serde_json::{json, Value};
use tauri::{AppHandle, Manager, Runtime};

#[cfg(windows)]
const EXE_NAME: &str = "csu-ai.exe";
#[cfg(not(windows))]
const EXE_NAME: &str = "csu-ai";

const CLI_DIR: &str = "csu-ai-cli";

#[derive(Debug, Clone)]
pub enum Cli {
    /// Frozen executable. Its path is also the stable `CSU_AI_HELPER_PATH`.
    Bundled { exe: PathBuf },
    #[cfg_attr(not(debug_assertions), allow(dead_code))]
    /// `uv run --project <project> csu-ai` (debug builds). No helper path is passed: the CLI
    /// keeps its own `helper_executable()` behaviour.
    Dev { uv: PathBuf, project: PathBuf },
    /// Debug-only fixtures: `<dir>/<command>.json`, `<dir>/login.ndjson`.
    #[cfg_attr(not(debug_assertions), allow(dead_code))]
    Mock { dir: PathBuf },
    /// No usable CLI; every call reports this reason.
    Missing { reason: String },
}

impl Cli {
    /// Path the CLI should write into `apiKeyHelper` / `statusLine`.
    pub fn helper_path(&self) -> Option<&Path> {
        match self {
            Cli::Bundled { exe } => Some(exe),
            _ => None,
        }
    }

    pub fn describe(&self) -> String {
        match self {
            Cli::Bundled { exe } => format!("bundled {}", exe.display()),
            Cli::Dev { uv, project } => {
                format!("dev {} run --project {} csu-ai", uv.display(), project.display())
            }
            Cli::Mock { dir } => format!("mock fixtures in {}", dir.display()),
            Cli::Missing { reason } => format!("no CLI: {reason}"),
        }
    }

    fn command(&self, args: &[&str]) -> Command {
        let mut cmd = match self {
            Cli::Bundled { exe } => {
                let mut c = Command::new(exe);
                c.env("CSU_AI_HELPER_PATH", exe);
                c
            }
            Cli::Dev { uv, project } => {
                let mut c = Command::new(uv);
                c.arg("run").arg("--quiet").arg("--project").arg(project).arg("csu-ai");
                c
            }
            Cli::Mock { .. } | Cli::Missing { .. } => unreachable!("does not spawn"),
        };
        cmd.arg("--json").args(args);
        cmd.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped());
        no_window(&mut cmd);
        cmd
    }
}

#[cfg(windows)]
fn no_window(cmd: &mut Command) {
    use std::os::windows::process::CommandExt;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    cmd.creation_flags(CREATE_NO_WINDOW);
}
#[cfg(not(windows))]
fn no_window(_cmd: &mut Command) {}

/// Managed state: the resolved CLI and the running login, if any.
pub struct Sidecar {
    pub cli: Cli,
    pub login: Mutex<Option<Child>>,
}

pub fn resolve<R: Runtime>(app: &AppHandle<R>) -> Result<Cli, String> {
    #[cfg(debug_assertions)]
    if let Some(dir) = std::env::var_os("CSU_AI_MOCK_DIR") {
        return Ok(Cli::Mock { dir: PathBuf::from(dir) });
    }

    if let Ok(res) = app.path().resource_dir() {
        let dir = res.join(CLI_DIR);
        if dir.join(EXE_NAME).is_file() {
            let dir = stable_dir(app, &dir)?;
            return Ok(Cli::Bundled { exe: dir.join(EXE_NAME) });
        }
    }

    #[cfg(debug_assertions)]
    {
        let uv = find_uv().ok_or_else(|| {
            "csu-ai CLI not bundled and `uv` not found for the dev fallback".to_string()
        })?;
        Ok(Cli::Dev { uv, project: repo_root() })
    }
    #[cfg(not(debug_assertions))]
    Err("csu-ai CLI is missing from this installation. Reinstall CSU AI.".to_string())
}

/// Repo root at compile time: `desktop/src-tauri/../..`.
#[cfg(debug_assertions)]
fn repo_root() -> PathBuf {
    let p = Path::new(env!("CARGO_MANIFEST_DIR")).join("..").join("..");
    p.canonicalize().unwrap_or(p)
}

/// GUI launches do not inherit the login shell PATH, so look in the usual spots.
#[cfg(debug_assertions)]
fn find_uv() -> Option<PathBuf> {
    let exe = if cfg!(windows) { "uv.exe" } else { "uv" };
    let mut dirs: Vec<PathBuf> = std::env::var_os("PATH")
        .map(|p| std::env::split_paths(&p).collect())
        .unwrap_or_default();
    if let Some(home) = std::env::var_os("HOME").or_else(|| std::env::var_os("USERPROFILE")) {
        let home = PathBuf::from(home);
        dirs.push(home.join(".local/bin"));
        dirs.push(home.join(".cargo/bin"));
    }
    dirs.push("/opt/homebrew/bin".into());
    dirs.push("/usr/local/bin".into());
    dirs.into_iter().map(|d| d.join(exe)).find(|p| p.is_file())
}

/// On a Linux AppImage, copy the CLI dir to a stable per-version location.
/// Everywhere else the installed resource dir is already stable.
fn stable_dir<R: Runtime>(app: &AppHandle<R>, installed: &Path) -> Result<PathBuf, String> {
    if !(cfg!(target_os = "linux") && std::env::var_os("APPIMAGE").is_some()) {
        return Ok(installed.to_path_buf());
    }
    let data = std::env::var_os("XDG_DATA_HOME")
        .map(PathBuf::from)
        .filter(|p| p.is_absolute())
        .or_else(|| app.path().home_dir().ok().map(|h| h.join(".local/share")))
        .ok_or("no home directory")?;
    let version = app.package_info().version.to_string();
    let parent = data.join("csu-ai").join("cli");
    let target = parent.join(&version);
    if target.join(EXE_NAME).is_file() {
        return Ok(target);
    }
    std::fs::create_dir_all(&parent).map_err(|e| format!("create {}: {e}", parent.display()))?;
    let tmp = parent.join(format!(".{version}.tmp-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&tmp);
    copy_tree(installed, &tmp).map_err(|e| format!("copy CLI to {}: {e}", tmp.display()))?;
    match std::fs::rename(&tmp, &target) {
        Ok(()) => Ok(target),
        // Another instance won the race.
        Err(_) if target.join(EXE_NAME).is_file() => {
            let _ = std::fs::remove_dir_all(&tmp);
            Ok(target)
        }
        Err(e) => Err(format!("rename to {}: {e}", target.display())),
    }
}

/// Recursive copy. `fs::copy` keeps permission bits, so the binary stays executable.
fn copy_tree(from: &Path, to: &Path) -> std::io::Result<()> {
    std::fs::create_dir_all(to)?;
    for entry in std::fs::read_dir(from)? {
        let entry = entry?;
        let ty = entry.file_type()?;
        let dest = to.join(entry.file_name());
        if ty.is_dir() {
            copy_tree(&entry.path(), &dest)?;
        } else if ty.is_symlink() {
            #[cfg(unix)]
            std::os::unix::fs::symlink(std::fs::read_link(entry.path())?, &dest)?;
        } else {
            std::fs::copy(entry.path(), &dest)?;
        }
    }
    Ok(())
}

fn internal(message: impl Into<String>) -> Value {
    json!({"ok": false, "error": {"code": "internal", "message": message.into()}})
}

fn tail(bytes: &[u8], max: usize) -> String {
    let s = String::from_utf8_lossy(bytes);
    let s = s.trim();
    let start = s.char_indices().rev().nth(max).map(|(i, _)| i).unwrap_or(0);
    s[start..].to_string()
}

/// Parse a single-object command's stdout. The JSON body wins over the exit
/// code; non-JSON stdout becomes an `internal` error carrying the stderr tail.
pub fn parse_envelope(stdout: &[u8], stderr: &[u8], status: Option<i32>) -> Value {
    let text = String::from_utf8_lossy(stdout);
    let line = text.lines().rev().find(|l| !l.trim().is_empty());
    if let Some(Ok(v)) = line.map(serde_json::from_str::<Value>) {
        if v.get("ok").and_then(Value::as_bool).is_some() {
            return v;
        }
    }
    let err = tail(stderr, 600);
    internal(format!(
        "csu-ai returned no JSON (exit {}). {}",
        status.map(|c| c.to_string()).unwrap_or_else(|| "signal".into()),
        if err.is_empty() { "No error output." } else { &err }
    ))
}

/// Run `csu-ai --json <args>` and return the envelope. Blocking: call from
/// `spawn_blocking`.
pub fn run_json(cli: &Cli, args: &[&str]) -> Value {
    if let Cli::Missing { reason } = cli {
        return internal(reason.clone());
    }
    if let Cli::Mock { dir } = cli {
        return run_mock(dir, args);
    }
    match cli.command(args).output() {
        Ok(out) => parse_envelope(&out.stdout, &out.stderr, out.status.code()),
        Err(e) => internal(format!("could not start csu-ai ({}): {e}", cli.describe())),
    }
}

/// Claude Desktop mode the mock CLI pretends to have set ("pro" / "gateway"),
/// so a click-through of the switch shows the new state.
static MOCK_DESKTOP_MODE: Mutex<Option<String>> = Mutex::new(None);

/// Fixture name: `<command>.json`, or `desktop-<sub>.json` for `desktop <sub>`.
pub fn mock_fixture_name(args: &[&str]) -> String {
    match args {
        ["desktop", sub, ..] if !sub.starts_with("--") => format!("desktop-{sub}.json"),
        [first, ..] => format!("{first}.json"),
        [] => "status.json".into(),
    }
}

fn run_mock(dir: &Path, args: &[&str]) -> Value {
    let name = mock_fixture_name(args);
    let mut v = match std::fs::read(dir.join(&name)) {
        Ok(b) => parse_envelope(&b, b"", Some(0)),
        Err(e) => return internal(format!("mock fixture {name}: {e}")),
    };
    if v["ok"] != true {
        return v;
    }
    let mut mode = MOCK_DESKTOP_MODE.lock().unwrap();
    match name.as_str() {
        "desktop-on.json" | "desktop-off.json" => {
            *mode = v["data"]["mode"].as_str().map(str::to_string);
        }
        "prepare-uninstall.json" => *mode = Some("pro".into()),
        _ => {}
    }
    let target = match name.as_str() {
        "status.json" => v["data"].get_mut("claude_desktop"),
        "desktop-status.json" => v.get_mut("data"),
        _ => None,
    };
    if let (Some(d), Some(m)) = (target, mode.as_deref()) {
        d["mode"] = Value::from(m);
        d["our_profile_applied"] = Value::from(m == "gateway");
    }
    v
}

/// Run `csu-ai --json login [--device-code]`, calling `emit` for each NDJSON
/// event. Always ends with exactly one `done` event.
pub fn run_login(state: &Sidecar, device_code: bool, mut emit: impl FnMut(Value)) {
    let done_fail = |code: &str, msg: String| {
        json!({"event": "done", "ok": false, "error": {"code": code, "message": msg}})
    };

    if let Cli::Missing { reason } = &state.cli {
        return emit(done_fail("internal", reason.clone()));
    }
    if let Cli::Mock { dir } = &state.cli {
        let body = std::fs::read_to_string(dir.join("login.ndjson")).unwrap_or_default();
        for line in body.lines().filter(|l| !l.trim().is_empty()) {
            if let Ok(v) = serde_json::from_str::<Value>(line) {
                emit(v);
                std::thread::sleep(std::time::Duration::from_millis(800));
            }
        }
        return;
    }

    let mut args: Vec<&str> = vec!["login"];
    if device_code {
        args.push("--device-code");
    }
    let mut child = match state.cli.command(&args).spawn() {
        Ok(c) => c,
        Err(e) => return emit(done_fail("internal", format!("could not start csu-ai: {e}"))),
    };
    let stdout = child.stdout.take();
    // Drain stderr on its own thread so a chatty CLI cannot fill the pipe.
    let stderr_thread = child.stderr.take().map(|mut s| {
        std::thread::spawn(move || {
            let mut buf = Vec::new();
            let _ = s.read_to_end(&mut buf);
            buf
        })
    });
    *state.login.lock().unwrap() = Some(child);

    let mut saw_done = false;
    if let Some(out) = stdout {
        for line in BufReader::new(out).lines() {
            let Ok(line) = line else { break };
            if line.trim().is_empty() {
                continue;
            }
            match serde_json::from_str::<Value>(&line) {
                Ok(v) => {
                    saw_done |= v.get("event").and_then(Value::as_str) == Some("done");
                    emit(v);
                }
                Err(_) => eprintln!("[csu-ai] non-JSON login line ignored: {line}"),
            }
        }
    }

    // stdout closed: process ended or was killed by cancel_login.
    let child = state.login.lock().unwrap().take();
    let cancelled = child.is_none();
    let status = child.and_then(|mut c| c.wait().ok());
    if !saw_done {
        if cancelled {
            emit(done_fail("login_cancelled", "Sign-in cancelled.".into()));
        } else {
            let err = stderr_thread.and_then(|t| t.join().ok()).unwrap_or_default();
            emit(done_fail(
                "login_failed",
                format!(
                    "Sign-in ended without a result (exit {}). {}",
                    status.and_then(|s| s.code()).map(|c| c.to_string()).unwrap_or("?".into()),
                    tail(&err, 600)
                ),
            ));
        }
    }
}

/// Kill a running login, if any. `run_login` then reports `login_cancelled`.
pub fn cancel_login(state: &Sidecar) -> bool {
    match state.login.lock().unwrap().take() {
        Some(mut c) => {
            let _ = c.kill();
            let _ = c.wait();
            true
        }
        None => false,
    }
}

/// Compare a CLI-reported path with ours: normalise separators and trailing
/// slashes; case-insensitive on Windows only.
pub fn same_path(a: &str, b: &Path) -> bool {
    let norm = |s: OsString| s.to_string_lossy().replace('\\', "/").trim_end_matches('/').to_string();
    let a = norm(OsString::from(a));
    let b = norm(b.as_os_str().to_os_string());
    if cfg!(windows) {
        a.eq_ignore_ascii_case(&b)
    } else {
        a == b
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn envelope_ok_passthrough() {
        let v = parse_envelope(br#"{"ok": true, "data": {"mode": "csu"}}"#, b"", Some(0));
        assert_eq!(v["data"]["mode"], "csu");
    }

    #[test]
    fn envelope_trusts_body_over_exit_code() {
        let v = parse_envelope(
            br#"{"ok": false, "error": {"code": "not_signed_in", "message": "x"}}"#,
            b"",
            Some(1),
        );
        assert_eq!(v["error"]["code"], "not_signed_in");
    }

    #[test]
    fn non_json_is_internal_with_stderr() {
        let v = parse_envelope(b"", b"usage: csu-ai ...\nerror: unrecognized arguments: --json", Some(2));
        assert_eq!(v["ok"], false);
        assert_eq!(v["error"]["code"], "internal");
        assert!(v["error"]["message"].as_str().unwrap().contains("--json"));
    }

    #[test]
    fn fixture_status_parses() {
        let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("../fixtures");
        let v = run_json(&Cli::Mock { dir }, &["status"]);
        assert_eq!(v["ok"], true);
        assert_eq!(v["data"]["gateway"]["balance_text"], "$12.40 left");
    }

    #[test]
    fn fixture_desktop_export_parses() {
        let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("../fixtures");
        let v = run_json(&Cli::Mock { dir }, &["desktop", "export", "--out", "/tmp/x.json"]);
        assert_eq!(v["ok"], true);
        assert!(v["data"]["steps"].as_array().unwrap().len() >= 2);
        assert_eq!(v["data"]["desktop_installed"], false);
    }

    #[test]
    fn mock_names_follow_desktop_subcommands() {
        assert_eq!(mock_fixture_name(&["status"]), "status.json");
        assert_eq!(mock_fixture_name(&["desktop", "on", "--restart"]), "desktop-on.json");
        assert_eq!(mock_fixture_name(&["desktop", "export"]), "desktop-export.json");
        assert_eq!(mock_fixture_name(&["prepare-uninstall", "--restart"]), "prepare-uninstall.json");
    }

    #[test]
    fn mock_switch_changes_reported_status() {
        let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("../fixtures");
        let cli = Cli::Mock { dir };
        let on = run_json(&cli, &["desktop", "on", "--restart"]);
        assert_eq!(on["data"]["mode"], "gateway");
        let s = run_json(&cli, &["status"]);
        assert_eq!(s["data"]["claude_desktop"]["mode"], "gateway");
        assert_eq!(s["data"]["claude_desktop"]["our_profile_applied"], true);
        run_json(&cli, &["desktop", "off"]);
        let s = run_json(&cli, &["desktop", "status"]);
        assert_eq!(s["data"]["mode"], "pro");
    }

    #[test]
    fn same_path_normalises() {
        assert!(same_path("/a/b/", Path::new("/a/b")));
        assert!(!same_path("/a/c", Path::new("/a/b")));
    }
}
