//! Tray / menu-bar icon. The window must stay reachable without it (stock
//! GNOME hides tray icons), so the tray is a convenience, never the only way in.

use serde_json::Value;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter, Manager};

use crate::commands;

pub struct TrayItems {
    status: MenuItem<tauri::Wry>,
    toggle: MenuItem<tauri::Wry>,
}

pub fn show_window(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

pub fn build(app: &AppHandle) -> tauri::Result<()> {
    let status = MenuItem::with_id(app, "status", "CSU AI: checking…", false, None::<&str>)?;
    let toggle = MenuItem::with_id(app, "toggle", "Turn on for Claude Code", true, None::<&str>)?;
    let open = MenuItem::with_id(app, "open", "Open CSU AI", true, None::<&str>)?;
    let updates = MenuItem::with_id(app, "updates", "Check for updates…", true, None::<&str>)?;
    let off_quit = MenuItem::with_id(app, "off_quit", "Turn off and quit", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
    let sep1 = PredefinedMenuItem::separator(app)?;
    let sep2 = PredefinedMenuItem::separator(app)?;
    let menu = Menu::with_items(
        app,
        &[&status, &toggle, &sep1, &open, &updates, &sep2, &off_quit, &quit],
    )?;

    let icon = tauri::image::Image::from_bytes(include_bytes!("../icons/tray-template.png"))?;
    TrayIconBuilder::with_id("main")
        .icon(icon)
        // macOS: monochrome template image that follows the menu bar theme.
        .icon_as_template(true)
        .tooltip("CSU AI")
        .menu(&menu)
        .show_menu_on_left_click(cfg!(target_os = "macos"))
        .on_menu_event(|app, event| match event.id().as_ref() {
            "open" => show_window(app),
            "updates" => {
                show_window(app);
                let _ = app.emit("tray://check-updates", ());
            }
            "toggle" => {
                let app = app.clone();
                tauri::async_runtime::spawn(async move {
                    let on = !is_on(&commands::status_and_tray(&app).await);
                    if on {
                        commands::turn_on(app.clone()).await;
                    } else {
                        commands::turn_off(app.clone()).await;
                    }
                    let _ = app.emit("status://changed", ());
                });
            }
            "off_quit" => {
                let app = app.clone();
                tauri::async_runtime::spawn(async move {
                    let r = commands::prepare_uninstall(app.clone()).await;
                    eprintln!("[csu-ai] turn off and quit: {r}");
                    app.exit(0);
                });
            }
            "quit" => app.exit(0),
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            // Windows: left click opens the window. (Linux sends no click events.)
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                if !cfg!(target_os = "macos") {
                    show_window(tray.app_handle());
                }
            }
        })
        .build(app)?;

    app.manage(TrayItems { status, toggle });
    Ok(())
}

fn is_on(v: &Value) -> bool {
    v["ok"] == true && v["data"]["mode"] == "csu"
}

/// Status line, e.g. "CSU AI: on — $12.40 left".
pub fn status_line(v: &Value) -> String {
    if v["ok"] != true {
        return "CSU AI: status unavailable".into();
    }
    let d = &v["data"];
    let mode = match d["mode"].as_str() {
        Some("csu") => "on",
        Some("personal") => "off",
        Some("mixed") => "mixed settings",
        _ => "unknown",
    };
    let extra = if d["signed_in"] != true {
        Some("not signed in".to_string())
    } else {
        d["gateway"]["balance_text"]
            .as_str()
            .or_else(|| d["gateway"]["message"].as_str())
            .map(str::to_string)
    };
    match extra {
        Some(e) if !e.is_empty() => format!("CSU AI: {mode} — {e}"),
        _ => format!("CSU AI: {mode}"),
    }
}

pub fn update_from_status(app: &AppHandle, v: &Value) {
    let Some(items) = app.try_state::<TrayItems>() else { return };
    let _ = items.status.set_text(status_line(v));
    let _ = items.toggle.set_text(if is_on(v) {
        "Turn off for Claude Code"
    } else {
        "Turn on for Claude Code"
    });
    if let Some(t) = app.tray_by_id("main") {
        let _ = t.set_tooltip(Some(status_line(v)));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn line_on_with_balance() {
        let v = json!({"ok": true, "data": {"mode": "csu", "signed_in": true,
            "gateway": {"state": "ok", "message": "OK", "balance_text": "$12.40 left"}}});
        assert_eq!(status_line(&v), "CSU AI: on — $12.40 left");
    }

    #[test]
    fn line_off_signed_out() {
        let v = json!({"ok": true, "data": {"mode": "personal", "signed_in": false, "gateway": null}});
        assert_eq!(status_line(&v), "CSU AI: off — not signed in");
    }

    #[test]
    fn line_error() {
        let v = json!({"ok": false, "error": {"code": "internal", "message": "x"}});
        assert_eq!(status_line(&v), "CSU AI: status unavailable");
    }
}
