//! Juice.lab desktop shell: a terminal launcher for Claude Code, Ollama, Hermes or any CLI.
//!
//! Each session is a real pseudo-terminal (PTY) running your login shell. Output streams to
//! the xterm.js view, is saved to a log so past sessions can be reopened, and is scanned for
//! GitHub pull request and claude.ai artifact links, which the sidebar counts per session.

mod store;

use std::collections::HashMap;
use std::io::{Read, Write};
use std::sync::{Arc, Mutex};

use portable_pty::{native_pty_system, Child, CommandBuilder, MasterPty, PtySize};
use regex::Regex;
use serde::Serialize;
use tauri::ipc::{Channel, InvokeResponseBody};
use tauri::{AppHandle, Emitter, Manager, RunEvent, State};

use store::{now_ms, Resource, SessionMeta, Settings, Store};

struct Live {
    writer: Box<dyn Write + Send>,
    master: Box<dyn MasterPty + Send>,
    killer: Box<dyn portable_pty::ChildKiller + Send + Sync>,
}

struct AppState {
    store: Arc<Store>,
    live: Arc<Mutex<HashMap<String, Live>>>,
}

#[derive(Serialize, Clone)]
struct SessionList {
    sessions: Vec<SessionMeta>,
    live: Vec<String>,
}

fn err<E: std::fmt::Display>(e: E) -> String {
    e.to_string()
}

// ---- Shell and environment --------------------------------------------------------------

fn default_shell() -> (String, Vec<String>) {
    if cfg!(windows) {
        ("powershell.exe".into(), vec!["-NoLogo".into()])
    } else {
        let shell = std::env::var("SHELL").ok().filter(|s| !s.is_empty()).unwrap_or_else(|| {
            if cfg!(target_os = "macos") { "/bin/zsh".into() } else { "/bin/bash".into() }
        });
        // A login shell reads ~/.zprofile / ~/.bash_profile, so PATH matches Terminal.app
        // even though apps opened from the Dock don't inherit it.
        (shell, vec!["-l".into()])
    }
}

fn home_dir() -> String {
    std::env::var(if cfg!(windows) { "USERPROFILE" } else { "HOME" }).unwrap_or_else(|_| ".".into())
}

fn expand_home(path: &str) -> String {
    if path == "~" {
        home_dir()
    } else if let Some(rest) = path.strip_prefix("~/") {
        format!("{}/{}", home_dir(), rest)
    } else {
        path.to_string()
    }
}

// ---- Link detection ---------------------------------------------------------------------

/// Characters that end a link (whitespace, quotes, brackets, OSC terminators, `#`, `?`, `/`).
const END: &str = r#"(?:[\s"'<>()\[\]{},;#?/\x07\x1b]|\.\s|\.$)"#;

struct Detector {
    csi: Regex,
    pr: Regex,
    artifact: Regex,
    carry: String,
}

impl Detector {
    fn new() -> Self {
        Detector {
            // Remove colour/cursor codes but keep OSC 8 hyperlink targets, which hold full URLs.
            csi: Regex::new(r"\x1b\[[0-?]*[ -/]*[@-~]").unwrap(),
            // Each link must be followed by a character that ends it, so a link still being
            // typed or streamed ("pull/1" on its way to "pull/12") is not counted early.
            pr: Regex::new(&format!(
                r"https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/(\d+){END}"
            ))
            .unwrap(),
            artifact: Regex::new(&format!(
                r"https://claude\.ai/(?:code/)?(?:public/)?artifacts?/([A-Za-z0-9_-]{{6,}}){END}"
            ))
            .unwrap(),
            carry: String::new(),
        }
    }

    /// Returns links found in this chunk (plus the tail of the previous one, so a URL split
    /// across two reads is still caught).
    fn scan(&mut self, bytes: &[u8]) -> Vec<Resource> {
        let text = format!("{}{}", self.carry, String::from_utf8_lossy(bytes));
        let plain = self.csi.replace_all(&text, "");
        let mut found = Vec::new();
        for c in self.pr.captures_iter(&plain) {
            found.push(Resource {
                kind: "pr".into(),
                url: format!("https://github.com/{}/{}/pull/{}", &c[1], &c[2], &c[3]),
                title: format!("{}/{}#{}", &c[1], &c[2], &c[3]),
            });
        }
        for c in self.artifact.captures_iter(&plain) {
            let url = c[0].trim_end_matches(|ch: char| !(ch.is_ascii_alphanumeric() || ch == '_' || ch == '-'));
            found.push(Resource {
                kind: "artifact".into(),
                url: url.to_string(),
                title: format!("Artifact {}", &c[1][..c[1].len().min(10)]),
            });
        }
        let keep = plain.len().saturating_sub(300);
        let mut start = keep;
        while !plain.is_char_boundary(start) {
            start += 1;
        }
        self.carry = plain[start..].to_string();
        found
    }
}

// ---- Commands ---------------------------------------------------------------------------

#[tauri::command]
fn list_sessions(state: State<AppState>) -> SessionList {
    let live = state.live.lock().unwrap().keys().cloned().collect();
    SessionList { sessions: state.store.list(), live }
}

#[tauri::command]
fn get_settings(state: State<AppState>) -> Settings {
    state.store.settings()
}

#[tauri::command]
fn save_settings(state: State<AppState>, settings: Settings) -> Result<Settings, String> {
    state.store.save_settings(&settings).map_err(err)?;
    Ok(state.store.settings())
}

#[tauri::command]
fn session_log(state: State<AppState>, id: String) -> Result<tauri::ipc::Response, String> {
    Ok(tauri::ipc::Response::new(state.store.read_log(&id).map_err(err)?))
}

#[tauri::command]
fn rename_session(app: AppHandle, state: State<AppState>, id: String, title: String) -> Result<(), String> {
    let meta = state.store.update(&id, |m| m.title = title.trim().chars().take(120).collect()).map_err(err)?;
    let _ = app.emit("session-updated", meta);
    Ok(())
}

#[tauri::command]
fn delete_session(state: State<AppState>, id: String) -> Result<(), String> {
    if state.live.lock().unwrap().contains_key(&id) {
        return Err("End the session before deleting it.".into());
    }
    state.store.delete(&id).map_err(err)
}

/// For Claude Code launchers, give the conversation a fixed ID (`--session-id`) so this
/// session can later reopen exactly that conversation with `claude --resume <id>`.
fn with_claude_session(command: &str) -> (String, Option<String>) {
    let words: Vec<&str> = command.split_whitespace().collect();
    let is_claude = words.first().map(|w| *w == "claude" || w.ends_with("/claude")).unwrap_or(false);
    let picks_own = words.iter().any(|w| {
        matches!(*w, "-c" | "--continue" | "-r" | "--resume" | "--session-id" | "-p" | "--print")
            || w.starts_with("--resume=")
            || w.starts_with("--session-id=")
    });
    if !is_claude || picks_own {
        return (command.to_string(), None);
    }
    let id = uuid::Uuid::new_v4().to_string();
    (format!("{command} --session-id {id}"), Some(id))
}

/// What to type when a closed session is resumed.
fn resume_command(meta: &SessionMeta) -> String {
    let first = meta.command.split_whitespace().next().unwrap_or("");
    let is_claude = first == "claude" || first.ends_with("/claude");
    match (&meta.agent_session, is_claude) {
        (Some(id), true) => format!("{first} --resume {id}"),
        (None, true) => format!("{first} --continue"),
        _ => meta.command.clone(),
    }
}

#[allow(clippy::too_many_arguments)]
#[tauri::command]
fn start_session(
    app: AppHandle,
    state: State<AppState>,
    name: String,
    command: String,
    cwd: Option<String>,
    resume: Option<String>,
    cols: u16,
    rows: u16,
    on_data: Channel<InvokeResponseBody>,
) -> Result<SessionMeta, String> {
    let settings = state.store.settings();
    let previous = match &resume {
        Some(id) => {
            if state.live.lock().unwrap().contains_key(id) {
                return Err("This session is already running".into());
            }
            Some(state.store.get(id).ok_or("No such session")?)
        }
        None => None,
    };
    let cwd = previous.as_ref().map(|m| m.cwd.clone()).or(cwd).filter(|c| !c.is_empty());
    let cwd = expand_home(cwd.as_deref().unwrap_or(&settings.start_folder));
    let cwd = if std::path::Path::new(&cwd).is_dir() { cwd } else { home_dir() };

    let pty = native_pty_system()
        .openpty(PtySize { rows: rows.max(5), cols: cols.max(20), pixel_width: 0, pixel_height: 0 })
        .map_err(err)?;
    let (shell, args) = default_shell();
    let mut cmd = CommandBuilder::new(&shell);
    cmd.args(&args);
    cmd.cwd(&cwd);
    cmd.env("TERM", "xterm-256color");
    cmd.env("COLORTERM", "truecolor");
    cmd.env("TERM_PROGRAM", "Juice");
    if std::env::var("LANG").map(|l| l.is_empty()).unwrap_or(true) {
        cmd.env("LANG", "en_US.UTF-8");
    }
    let mut child: Box<dyn Child + Send + Sync> = pty.slave.spawn_command(cmd).map_err(err)?;
    drop(pty.slave);
    let killer = child.clone_killer();
    let mut reader = pty.master.try_clone_reader().map_err(err)?;
    let writer = pty.master.take_writer().map_err(err)?;

    // `typed` is what goes into the shell; `meta.command` keeps the launcher's own command.
    let (meta, typed) = match previous {
        Some(prev) => {
            let typed = resume_command(&prev);
            state.store.append_log(&prev.id, b"\r\n\x1b[2m--- resumed ---\x1b[0m\r\n");
            let meta = state
                .store
                .update(&prev.id, |m| {
                    m.ended_at = None;
                    m.exit_code = None;
                    m.resumed_at = Some(now_ms());
                })
                .map_err(err)?;
            (meta, typed)
        }
        None => {
            let command = command.trim().to_string();
            let (typed, agent_session) = with_claude_session(&command);
            let title = if command.is_empty() { name.clone() } else { format!("{name} · {command}") };
            let meta = SessionMeta {
                id: uuid::Uuid::new_v4().simple().to_string()[..12].to_string(),
                title: title.chars().take(120).collect(),
                preset: name,
                command,
                cwd,
                started_at: now_ms(),
                ended_at: None,
                exit_code: None,
                resources: vec![],
                agent_session,
                resumed_at: None,
            };
            state.store.insert(meta.clone()).map_err(err)?;
            (meta, typed)
        }
    };

    state.live.lock().unwrap().insert(meta.id.clone(), Live { writer, master: pty.master, killer });

    // Output pump: terminal view, log file, link detection.
    let id = meta.id.clone();
    let store = state.store.clone();
    let app2 = app.clone();
    let live_for_cmd = state.live.clone();
    // Typed into the shell once it has printed something (its prompt), so the shell stays
    // open when the command exits and the command isn't echoed twice.
    let mut pending_cmd = (!typed.is_empty())
        .then(|| format!("{}{}", typed, if cfg!(windows) { "\r" } else { "\n" }));
    std::thread::spawn(move || {
        let mut detector = Detector::new();
        let mut buf = [0u8; 16 * 1024];
        loop {
            match reader.read(&mut buf) {
                Ok(0) | Err(_) => break,
                Ok(n) => {
                    let chunk = &buf[..n];
                    let _ = on_data.send(InvokeResponseBody::Raw(chunk.to_vec()));
                    if let Some(cmd) = pending_cmd.take() {
                        std::thread::sleep(std::time::Duration::from_millis(150));
                        if let Some(s) = live_for_cmd.lock().unwrap().get_mut(&id) {
                            let _ = s.writer.write_all(cmd.as_bytes());
                            let _ = s.writer.flush();
                        }
                    }
                    store.append_log(&id, chunk);
                    let found = detector.scan(chunk);
                    if !found.is_empty() {
                        if let Ok(Some(meta)) = store.add_resources(&id, found) {
                            let _ = app2.emit("session-updated", meta);
                        }
                    }
                }
            }
        }
    });

    // Exit watcher.
    let id = meta.id.clone();
    let store = state.store.clone();
    let live = state.live.clone();
    std::thread::spawn(move || {
        let code = child.wait().map(|s| s.exit_code() as i32).ok();
        live.lock().unwrap().remove(&id);
        if let Ok(meta) = store.update(&id, |m| {
            m.ended_at = Some(now_ms());
            m.exit_code = code;
        }) {
            let _ = app.emit("session-updated", meta);
        }
        let _ = app.emit("session-ended", id);
    });

    Ok(meta)
}

/// Opens a web link in the default browser. Only http(s) links are allowed.
#[tauri::command]
fn open_link(app: AppHandle, url: String) -> Result<(), String> {
    use tauri_plugin_opener::OpenerExt;
    if !(url.starts_with("https://") || url.starts_with("http://")) {
        return Err("Only web links can be opened".into());
    }
    app.opener().open_url(url, None::<&str>).map_err(err)
}

#[tauri::command]
fn write_session(state: State<AppState>, id: String, data: String) -> Result<(), String> {
    let mut live = state.live.lock().unwrap();
    let s = live.get_mut(&id).ok_or("Session has ended")?;
    s.writer.write_all(data.as_bytes()).map_err(err)?;
    s.writer.flush().map_err(err)
}

#[tauri::command]
fn resize_session(state: State<AppState>, id: String, cols: u16, rows: u16) -> Result<(), String> {
    let live = state.live.lock().unwrap();
    if let Some(s) = live.get(&id) {
        s.master
            .resize(PtySize { rows: rows.max(5), cols: cols.max(20), pixel_width: 0, pixel_height: 0 })
            .map_err(err)?;
    }
    Ok(())
}

#[tauri::command]
fn end_session(state: State<AppState>, id: String) -> Result<(), String> {
    if let Some(s) = state.live.lock().unwrap().get_mut(&id) {
        s.killer.kill().map_err(err)?;
    }
    Ok(())
}

pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .setup(|app| {
            let dir = app.path().app_data_dir()?;
            let store = Store::open(dir)?;
            app.manage(AppState { store: Arc::new(store), live: Arc::new(Mutex::new(HashMap::new())) });
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            list_sessions,
            get_settings,
            save_settings,
            session_log,
            rename_session,
            delete_session,
            start_session,
            write_session,
            resize_session,
            end_session,
            open_link
        ])
        .build(tauri::generate_context!())
        .expect("error while building Juice.lab");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            // Close every terminal when the app quits.
            if let Some(state) = handle.try_state::<AppState>() {
                for (_, mut s) in state.live.lock().unwrap().drain() {
                    let _ = s.killer.kill();
                }
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn finds_pr_and_artifact_links_through_colour_codes_and_split_reads() {
        let mut d = Detector::new();
        let a = d.scan(b"Opened \x1b[1;34mhttps://github.com/jheran007/JuiceAI/pull/5\x1b[0m and https://claude.ai/art");
        assert_eq!(a.len(), 1);
        assert_eq!(a[0].title, "jheran007/JuiceAI#5");
        let b = d.scan(b"ifact/Cww5jd3eTQAz6PGXPLfJU3 done");
        assert!(b.iter().any(|r| r.kind == "artifact" && r.url.ends_with("Cww5jd3eTQAz6PGXPLfJU3")));
    }

    #[test]
    fn ignores_links_still_being_typed() {
        let mut d = Detector::new();
        let mut all = Vec::new();
        for ch in "echo https://github.com/o/r/pull/123 https://claude.ai/artifact/abcdefgh123\r\n".bytes() {
            all.extend(d.scan(&[ch]));
        }
        all.dedup();
        let urls: Vec<_> = all.iter().map(|r| r.url.as_str()).collect();
        assert!(urls.contains(&"https://github.com/o/r/pull/123"));
        assert!(urls.contains(&"https://claude.ai/artifact/abcdefgh123"));
        assert!(!urls.iter().any(|u| u.ends_with("/pull/1") || u.ends_with("/pull/12")));
        assert!(!urls.iter().any(|u| u.ends_with("abcdefgh12")));
    }

    #[test]
    fn finds_osc8_hyperlink_targets() {
        let mut d = Detector::new();
        let found = d.scan(b"\x1b]8;;https://github.com/o/r/pull/12\x07PR #12\x1b]8;;\x07");
        assert_eq!(found[0].url, "https://github.com/o/r/pull/12");
    }

    #[test]
    fn claude_sessions_get_an_id_and_resume_by_it() {
        let (typed, id) = with_claude_session("claude");
        let id = id.expect("claude gets a session id");
        assert_eq!(typed, format!("claude --session-id {id}"));
        assert_eq!(with_claude_session("claude --continue").1, None);
        assert_eq!(with_claude_session("ollama list").1, None);

        let mut meta = store::tests_meta("x");
        meta.command = "claude".into();
        meta.agent_session = Some(id.clone());
        assert_eq!(resume_command(&meta), format!("claude --resume {id}"));
        meta.agent_session = None;
        assert_eq!(resume_command(&meta), "claude --continue");
        meta.command = "ollama run qwen3".into();
        assert_eq!(resume_command(&meta), "ollama run qwen3");
    }

    #[test]
    fn expands_home() {
        assert!(expand_home("~/x").ends_with("/x"));
        assert_eq!(expand_home("/tmp"), "/tmp");
    }
}
