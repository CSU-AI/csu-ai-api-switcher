//! Tauri commands. Each returns the contract envelope as JSON; the frontend
//! types it (desktop/src/contract.ts).

use serde_json::Value;
use tauri::ipc::Channel;
use tauri::{AppHandle, Manager, State};

use crate::sidecar::{self, Sidecar};
use crate::tray;

async fn run(app: &AppHandle, args: &[&str]) -> Value {
    let app2 = app.clone();
    let args: Vec<String> = args.iter().map(|s| s.to_string()).collect();
    let v = tauri::async_runtime::spawn_blocking(move || {
        let state = app2.state::<Sidecar>();
        let args: Vec<&str> = args.iter().map(String::as_str).collect();
        sidecar::run_json(&state.cli, &args)
    })
    .await
    .unwrap_or_else(|e| serde_json::json!({"ok": false, "error": {"code": "internal", "message": e.to_string()}}));
    v
}

/// Run `status` and refresh the tray line.
pub async fn status_and_tray(app: &AppHandle) -> Value {
    let v = run(app, &["status"]).await;
    tray::update_from_status(app, &v);
    v
}

#[tauri::command]
pub async fn status(app: AppHandle) -> Value {
    status_and_tray(&app).await
}

#[tauri::command]
pub async fn turn_on(app: AppHandle) -> Value {
    let v = run(&app, &["on"]).await;
    status_and_tray(&app).await;
    v
}

#[tauri::command]
pub async fn turn_off(app: AppHandle) -> Value {
    let v = run(&app, &["off"]).await;
    status_and_tray(&app).await;
    v
}

#[tauri::command]
pub async fn logout(app: AppHandle) -> Value {
    let v = run(&app, &["logout"]).await;
    status_and_tray(&app).await;
    v
}

/// `restart`: quit and reopen Claude Desktop if it is running (the UI asked first).
#[tauri::command]
pub async fn prepare_uninstall(app: AppHandle, restart: Option<bool>) -> Value {
    let mut args = vec!["prepare-uninstall"];
    if restart.unwrap_or(false) {
        args.push("--restart");
    }
    let v = run(&app, &args).await;
    status_and_tray(&app).await;
    v
}

/// Build the Claude Desktop gateway profile for manual import. `out` is an optional save path.
#[tauri::command]
pub async fn desktop_profile(app: AppHandle, out: Option<String>) -> Value {
    match out.as_deref().filter(|s| !s.is_empty()) {
        Some(path) => run(&app, &["desktop", "export", "--out", path]).await,
        None => run(&app, &["desktop", "export"]).await,
    }
}

/// Switch Claude Desktop: `gateway` true = CSU AI Gateway, false = Claude Pro.
/// `restart` lets the CLI quit and reopen a running Claude Desktop.
#[tauri::command]
pub async fn desktop_switch(app: AppHandle, gateway: bool, restart: bool) -> Value {
    let mut args = vec!["desktop", if gateway { "on" } else { "off" }];
    if restart {
        args.push("--restart");
    }
    let v = run(&app, &args).await;
    status_and_tray(&app).await;
    v
}

/// Streams NDJSON login events over `on_event`. Resolves after the `done` event.
#[tauri::command]
pub async fn login(
    app: AppHandle,
    device_code: bool,
    on_event: Channel<Value>,
) -> Result<(), String> {
    let app2 = app.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let state = app2.state::<Sidecar>();
        sidecar::run_login(&state, device_code, |ev| {
            let _ = on_event.send(ev);
        });
    })
    .await
    .map_err(|e| e.to_string())?;
    status_and_tray(&app).await;
    Ok(())
}

#[tauri::command]
pub fn cancel_login(state: State<'_, Sidecar>) -> bool {
    sidecar::cancel_login(&state)
}

/// Startup: run `status`; if Claude Code points at a different helper path
/// (app moved or updated), run `on` again so it points here.
pub async fn startup_repoint(app: AppHandle) {
    let helper = app.state::<Sidecar>().cli.helper_path().map(|p| p.to_path_buf());
    let v = status_and_tray(&app).await;
    eprintln!("[csu-ai] startup status: {v}");
    let (Some(helper), Some(data)) = (helper, v.get("data")) else { return };
    if v["ok"] != true || data["mode"] != "csu" {
        return;
    }
    let current = data["helper_path"].as_str().unwrap_or("");
    if !sidecar::same_path(current, &helper) {
        eprintln!("[csu-ai] helper path {current:?} != {helper:?}; running `on` to repoint");
        let r = run(&app, &["on"]).await;
        eprintln!("[csu-ai] repoint result: {r}");
        status_and_tray(&app).await;
    }
    let _ = tauri::Emitter::emit(&app, "status://changed", ());
}
