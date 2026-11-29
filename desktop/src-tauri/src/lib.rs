mod commands;
mod sidecar;
mod tray;

use std::sync::Mutex;

use tauri::{Manager, RunEvent, WindowEvent};
use tauri_plugin_autostart::MacosLauncher;

pub fn run() {
    let app = tauri::Builder::default()
        // Must be first: a second launch focuses the existing window and exits.
        .plugin(tauri_plugin_single_instance::init(|app, _argv, _cwd| {
            tray::show_window(app);
        }))
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_process::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        // Registered so the UI toggle works; never enabled from code.
        .plugin(tauri_plugin_autostart::init(MacosLauncher::LaunchAgent, None))
        .setup(|app| {
            let handle = app.handle().clone();
            let cli = sidecar::resolve(&handle).unwrap_or_else(|e| {
                eprintln!("[csu-ai] {e}");
                // Keep the app usable; every call will report this error.
                sidecar::Cli::Dev { uv: "uv".into(), project: ".".into() }
            });
            eprintln!("[csu-ai] using {}", cli.describe());
            app.manage(sidecar::Sidecar { cli, login: Mutex::new(None) });

            if let Err(e) = tray::build(&handle) {
                // No tray (e.g. GNOME without AppIndicator): the window still works.
                eprintln!("[csu-ai] tray unavailable: {e}");
            }
            tauri::async_runtime::spawn(commands::startup_repoint(handle));
            Ok(())
        })
        .on_window_event(|window, event| {
            // Close-to-tray, but only hide if a tray exists; otherwise quit
            // would be unreachable on desktops without tray support.
            if let WindowEvent::CloseRequested { api, .. } = event {
                if window.app_handle().tray_by_id("main").is_some() {
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
        })
        .invoke_handler(tauri::generate_handler![
            commands::status,
            commands::turn_on,
            commands::turn_off,
            commands::login,
            commands::cancel_login,
            commands::logout,
            commands::prepare_uninstall,
            commands::desktop_profile,
        ])
        .build(tauri::generate_context!())
        .expect("error while building CSU AI");

    app.run(|app, event| {
        #[cfg(target_os = "macos")]
        if let RunEvent::Reopen { .. } = event {
            tray::show_window(app);
        }
        let _ = (app, &event);
    });
}
