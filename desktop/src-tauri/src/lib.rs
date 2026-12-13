//! Juice.lab desktop shell. Starts the bundled Python agent server (the `juice-server`
//! sidecar) on a free localhost port with a random token, and hands both to the web UI.

use std::net::TcpListener;
use std::sync::Mutex;

use serde::Serialize;
use tauri::{Manager, RunEvent, State};
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

#[derive(Clone, Serialize)]
struct ServerInfo {
    url: String,
    token: String,
}

struct Server {
    info: ServerInfo,
    child: Mutex<Option<CommandChild>>,
}

#[tauri::command]
fn server_info(server: State<Server>) -> ServerInfo {
    server.info.clone()
}

fn free_port() -> u16 {
    TcpListener::bind("127.0.0.1:0")
        .and_then(|l| l.local_addr())
        .map(|a| a.port())
        .unwrap_or(8765)
}

pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_opener::init())
        .invoke_handler(tauri::generate_handler![server_info])
        .setup(|app| {
            // For UI development: point at a server you started yourself with `juice serve`.
            if let Ok(url) = std::env::var("JUICE_SERVER_URL") {
                let token = std::env::var("JUICE_SERVER_TOKEN").unwrap_or_default();
                app.manage(Server { info: ServerInfo { url, token }, child: Mutex::new(None) });
                return Ok(());
            }

            let port = free_port();
            let pid = std::process::id().to_string();
            let token = format!("{}{}", uuid::Uuid::new_v4().simple(), uuid::Uuid::new_v4().simple());
            let (mut rx, child) = app
                .shell()
                .sidecar("juice-server")?
                .args(["--port", &port.to_string(), "--parent-pid", &pid])
                .env("JUICE_SERVER_TOKEN", &token)
                .spawn()?;

            // Forward the server's output to our stderr (visible when run from a terminal).
            tauri::async_runtime::spawn(async move {
                while let Some(event) = rx.recv().await {
                    match event {
                        CommandEvent::Stdout(line) | CommandEvent::Stderr(line) => {
                            eprintln!("[juice-server] {}", String::from_utf8_lossy(&line).trim_end());
                        }
                        CommandEvent::Terminated(status) => {
                            eprintln!("[juice-server] exited: {:?}", status.code);
                        }
                        _ => {}
                    }
                }
            });

            app.manage(Server {
                info: ServerInfo { url: format!("http://127.0.0.1:{port}"), token },
                child: Mutex::new(Some(child)),
            });
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Juice.lab");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            if let Some(server) = handle.try_state::<Server>() {
                if let Some(child) = server.child.lock().unwrap().take() {
                    let _ = child.kill();
                }
            }
        }
    });
}
