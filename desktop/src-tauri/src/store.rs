//! Session history on disk, in the app's data folder:
//!   sessions.json        index of every session (title, command, folder, times, links found)
//!   logs/<id>.log        raw terminal output, so a past session can be shown again
//!   settings.json        launcher presets and the start folder

use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::PathBuf;
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};

const MAX_LOG_BYTES: u64 = 8 * 1024 * 1024;
const KEEP_LOG_BYTES: usize = 4 * 1024 * 1024;

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct Resource {
    pub kind: String, // pr | artifact
    pub url: String,
    pub title: String,
}

#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct SessionMeta {
    pub id: String,
    pub title: String,
    pub preset: String,
    pub command: String,
    pub cwd: String,
    pub started_at: u64,
    pub ended_at: Option<u64>,
    pub exit_code: Option<i32>,
    #[serde(default)]
    pub resources: Vec<Resource>,
    /// Claude Code conversation id (`--session-id`), used to resume the same conversation.
    #[serde(default)]
    pub agent_session: Option<String>,
    /// Last time the session was resumed; it sorts by this so resumed sessions move up.
    #[serde(default)]
    pub resumed_at: Option<u64>,
}

impl SessionMeta {
    pub fn last_active(&self) -> u64 {
        self.resumed_at.unwrap_or(self.started_at)
    }
}

#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct Preset {
    pub name: String,
    pub command: String,
}

#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct Settings {
    pub presets: Vec<Preset>,
    pub start_folder: String,
    #[serde(default = "default_font_size")]
    pub font_size: u16,
}

fn default_font_size() -> u16 {
    13
}

impl Default for Settings {
    fn default() -> Self {
        let p = |name: &str, command: &str| Preset { name: name.into(), command: command.into() };
        Settings {
            presets: vec![
                p("Claude Code", "claude"),
                p("Shell", ""),
                p("Ollama", "ollama list"),
                p("Hermes", "hermes"),
                p("Juice agent", "juice --help"),
            ],
            start_folder: "~".into(),
            font_size: default_font_size(),
        }
    }
}

pub fn now_ms() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_millis() as u64).unwrap_or(0)
}

pub struct Store {
    dir: PathBuf,
    sessions: Mutex<Vec<SessionMeta>>,
}

impl Store {
    pub fn open(dir: PathBuf) -> std::io::Result<Self> {
        fs::create_dir_all(dir.join("logs"))?;
        let mut sessions: Vec<SessionMeta> = fs::read(dir.join("sessions.json"))
            .ok()
            .and_then(|b| serde_json::from_slice(&b).ok())
            .unwrap_or_default();
        // Sessions still marked running belong to a previous launch: they ended with it.
        for s in sessions.iter_mut().filter(|s| s.ended_at.is_none()) {
            s.ended_at = Some(s.started_at);
        }
        let store = Store { dir, sessions: Mutex::new(sessions) };
        store.flush(&store.sessions.lock().unwrap())?;
        Ok(store)
    }

    fn flush(&self, sessions: &[SessionMeta]) -> std::io::Result<()> {
        let tmp = self.dir.join("sessions.json.tmp");
        fs::write(&tmp, serde_json::to_vec_pretty(sessions)?)?;
        fs::rename(tmp, self.dir.join("sessions.json"))
    }

    fn log_path(&self, id: &str) -> PathBuf {
        // ids are generated here (hex), but never let one name a path outside logs/.
        let safe: String = id.chars().filter(|c| c.is_ascii_alphanumeric()).collect();
        self.dir.join("logs").join(format!("{safe}.log"))
    }

    pub fn list(&self) -> Vec<SessionMeta> {
        let mut v = self.sessions.lock().unwrap().clone();
        v.sort_by_key(|s| std::cmp::Reverse(s.last_active()));
        v
    }

    pub fn get(&self, id: &str) -> Option<SessionMeta> {
        self.sessions.lock().unwrap().iter().find(|m| m.id == id).cloned()
    }

    pub fn insert(&self, meta: SessionMeta) -> std::io::Result<()> {
        let mut s = self.sessions.lock().unwrap();
        s.push(meta);
        self.flush(&s)
    }

    pub fn update(&self, id: &str, f: impl FnOnce(&mut SessionMeta)) -> std::io::Result<SessionMeta> {
        let mut s = self.sessions.lock().unwrap();
        let meta = s
            .iter_mut()
            .find(|m| m.id == id)
            .ok_or_else(|| std::io::Error::new(std::io::ErrorKind::NotFound, "No such session"))?;
        f(meta);
        let out = meta.clone();
        self.flush(&s)?;
        Ok(out)
    }

    /// Adds links not seen before in this session. Returns the session if anything changed.
    pub fn add_resources(&self, id: &str, found: Vec<Resource>) -> std::io::Result<Option<SessionMeta>> {
        let mut s = self.sessions.lock().unwrap();
        let Some(meta) = s.iter_mut().find(|m| m.id == id) else { return Ok(None) };
        let mut changed = false;
        for r in found {
            if !meta.resources.iter().any(|x| x.url == r.url) {
                meta.resources.push(r);
                changed = true;
            }
        }
        if !changed {
            return Ok(None);
        }
        let out = meta.clone();
        self.flush(&s)?;
        Ok(Some(out))
    }

    pub fn delete(&self, id: &str) -> std::io::Result<()> {
        let mut s = self.sessions.lock().unwrap();
        s.retain(|m| m.id != id);
        let _ = fs::remove_file(self.log_path(id));
        self.flush(&s)
    }

    pub fn append_log(&self, id: &str, bytes: &[u8]) {
        let path = self.log_path(id);
        if let Ok(mut f) = OpenOptions::new().create(true).append(true).open(&path) {
            let _ = f.write_all(bytes);
        }
        if fs::metadata(&path).map(|m| m.len() > MAX_LOG_BYTES).unwrap_or(false) {
            if let Ok(all) = fs::read(&path) {
                let _ = fs::write(&path, &all[all.len() - KEEP_LOG_BYTES..]);
            }
        }
    }

    pub fn read_log(&self, id: &str) -> std::io::Result<Vec<u8>> {
        match fs::read(self.log_path(id)) {
            Ok(b) => Ok(b),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(vec![]),
            Err(e) => Err(e),
        }
    }

    pub fn settings(&self) -> Settings {
        fs::read(self.dir.join("settings.json"))
            .ok()
            .and_then(|b| serde_json::from_slice(&b).ok())
            .unwrap_or_default()
    }

    pub fn save_settings(&self, settings: &Settings) -> std::io::Result<()> {
        fs::write(self.dir.join("settings.json"), serde_json::to_vec_pretty(settings)?)
    }
}

#[cfg(test)]
pub fn tests_meta(id: &str) -> SessionMeta {
    tests::meta(id)
}

#[cfg(test)]
mod tests {
    use super::*;

    pub fn meta(id: &str) -> SessionMeta {
        SessionMeta {
            id: id.into(),
            title: "t".into(),
            preset: "Shell".into(),
            command: "".into(),
            cwd: "/".into(),
            started_at: 1,
            ended_at: None,
            exit_code: None,
            resources: vec![],
            agent_session: None,
            resumed_at: None,
        }
    }

    #[test]
    fn sessions_persist_and_links_dedupe() {
        let dir = std::env::temp_dir().join(format!("juice-store-{}", now_ms()));
        let store = Store::open(dir.clone()).unwrap();
        store.insert(meta("abc")).unwrap();
        let pr = Resource { kind: "pr".into(), url: "https://github.com/o/r/pull/1".into(), title: "o/r#1".into() };
        assert!(store.add_resources("abc", vec![pr.clone()]).unwrap().is_some());
        assert!(store.add_resources("abc", vec![pr]).unwrap().is_none());
        store.append_log("abc", b"hello");
        drop(store);

        let again = Store::open(dir).unwrap();
        let s = &again.list()[0];
        assert_eq!(s.resources.len(), 1);
        assert!(s.ended_at.is_some(), "a session left running is closed on reopen");
        assert_eq!(again.read_log("abc").unwrap(), b"hello");
        assert_eq!(again.read_log("../../etc/passwd").unwrap(), Vec::<u8>::new());
    }
}
