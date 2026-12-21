//! Persistent local stream analytics corresponding to `gui/stream_stats.py`.
use serde::{Deserialize, Serialize};
use std::{
    fs::{self, OpenOptions},
    io::Write,
    path::{Path, PathBuf},
    time::{Instant, SystemTime, UNIX_EPOCH},
};

const SCHEMA_VERSION: u32 = 1;

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Sample {
    pub at: i64,
    pub viewers: u64,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct GamePeriod {
    pub name: String,
    pub seconds: u64,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct StreamSession {
    pub stream_id: String,
    pub started_at: String,
    pub title: String,
    pub samples: Vec<Sample>,
    pub games: Vec<GamePeriod>,
    #[serde(default)]
    pub last_seen: i64,
    #[serde(default)]
    pub followers_baseline: Option<u64>,
    #[serde(default)]
    pub followers_current: Option<u64>,
    #[serde(default)]
    pub messages: Option<u64>,
    #[serde(default)]
    pub chatters: Option<u64>,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct StreamStats {
    #[serde(default)]
    schema_version: u32,
    pub sessions: Vec<StreamSession>,
    pub followers_last: Option<u64>,
    current: Option<StreamSession>,
    current_id: String,
    last_game: String,
    game_since: i64,
    last_sample: i64,
    #[serde(skip)]
    dirty: bool,
    #[serde(skip)]
    last_saved: Option<Instant>,
    #[serde(skip)]
    persistence_enabled: bool,
}

impl Default for StreamStats {
    fn default() -> Self {
        Self {
            schema_version: SCHEMA_VERSION,
            sessions: Vec::new(),
            followers_last: None,
            current: None,
            current_id: String::new(),
            last_game: String::new(),
            game_since: 0,
            last_sample: 0,
            dirty: false,
            last_saved: None,
            persistence_enabled: true,
        }
    }
}

fn now() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs() as i64
}
fn storage_file() -> PathBuf {
    crate::paths::storage_dirs().2.join("stream_stats.json")
}

impl StreamStats {
    pub fn load() -> Self {
        let path = storage_file();
        match Self::load_from_path(&path) {
            Ok(stats) => stats,
            Err(error) => {
                eprintln!("Не удалось загрузить stream_stats.json; исходная история сохранена, запись статистики отключена: {error}");
                let mut stats = Self::default();
                stats.persistence_enabled = false;
                stats
            }
        }
    }

    pub fn load_from_path(path: &Path) -> Result<Self, String> {
        let bytes = match fs::read(path) {
            Ok(bytes) => bytes,
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                return Ok(Self::default());
            }
            Err(error) => return Err(format!("ошибка чтения: {error}")),
        };
        let mut stats: Self = serde_json::from_slice(&bytes)
            .map_err(|error| format!("некорректный JSON: {error}"))?;
        if stats.schema_version > SCHEMA_VERSION {
            return Err(format!(
                "неподдерживаемая версия схемы {} (поддерживается {})",
                stats.schema_version, SCHEMA_VERSION
            ));
        }
        if stats.schema_version == 0 {
            let backup = path.with_file_name("stream_stats.json.pre-v1.bak");
            if !backup.exists() {
                match OpenOptions::new()
                    .write(true)
                    .create_new(true)
                    .open(&backup)
                {
                    Ok(mut file) => {
                        let backup_result = file.write_all(&bytes).and_then(|_| file.sync_all());
                        if let Err(error) = backup_result {
                            // Close the handle first (required on Windows), then
                            // remove any partial file so a later launch cannot
                            // mistake it for a completed backup.
                            drop(file);
                            let _ = fs::remove_file(&backup);
                            return Err(format!(
                                "не удалось надёжно сохранить резервную копию: {error}"
                            ));
                        }
                    }
                    Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {
                        // Another process completed the one-time backup first.
                    }
                    Err(error) => {
                        return Err(format!(
                            "не удалось создать резервную копию {}: {error}",
                            backup.display()
                        ));
                    }
                }
            }
            stats.schema_version = SCHEMA_VERSION;
            stats.persistence_enabled = true;
            stats.save_to_path(path)?;
        }
        stats.persistence_enabled = true;
        stats.dirty = false;
        stats.last_saved = None;
        Ok(stats)
    }

    pub fn save_to_path(&self, path: &Path) -> Result<(), String> {
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent).map_err(|e| e.to_string())?;
        }
        let bytes = serde_json::to_vec_pretty(self).map_err(|e| e.to_string())?;
        let tmp = path.with_extension("json.tmp");
        fs::write(&tmp, bytes).map_err(|e| e.to_string())?;
        fs::rename(tmp, path).map_err(|e| e.to_string())
    }

    pub fn save(&self) -> Result<(), String> {
        if !self.persistence_enabled {
            return Err(
                "сохранение отключено: файл статистики не прошёл проверку или миграцию".into(),
            );
        }
        self.save_to_path(&storage_file())
    }
    pub fn update_stream(
        &mut self,
        stream_id: &str,
        started_at: &str,
        title: &str,
        viewers: u64,
        game_name: &str,
        at: i64,
    ) {
        if stream_id.is_empty() {
            return;
        }
        if self
            .current
            .as_ref()
            .is_some_and(|s| s.stream_id != stream_id)
        {
            self.finish(at);
        }
        if self.current.is_none() {
            self.current_id = stream_id.into();
            self.current = Some(StreamSession {
                stream_id: stream_id.into(),
                started_at: started_at.into(),
                title: title.into(),
                samples: Vec::new(),
                games: Vec::new(),
                last_seen: at,
                followers_baseline: None,
                followers_current: None,
                messages: None,
                chatters: None,
            });
            self.last_game.clear();
            self.game_since = at;
            self.last_sample = 0;
        }
        let current = self.current.as_mut().unwrap();
        if current.samples.is_empty() || at - self.last_sample >= 30 {
            current.samples.push(Sample { at, viewers });
            if current.samples.len() > 5000 {
                current.samples.drain(..current.samples.len() - 5000);
            }
            self.last_sample = at;
        }
        let game = if game_name.is_empty() {
            "Без категории"
        } else {
            game_name
        };
        if game != self.last_game {
            if !self.last_game.is_empty() {
                current.games.push(GamePeriod {
                    name: self.last_game.clone(),
                    seconds: at.saturating_sub(self.game_since) as u64,
                });
            }
            self.last_game = game.into();
            self.game_since = at;
        }
        if !title.is_empty() {
            current.title = title.into();
        }
        current.last_seen = at;
        self.mark_dirty();
        self.save_if_due();
    }
    pub fn update_followers(&mut self, total: u64) {
        self.followers_last = Some(total);
        if let Some(current) = self.current.as_mut() {
            current.followers_baseline.get_or_insert(total);
            current.followers_current = Some(total);
        }
        self.mark_dirty();
        self.save_if_due();
    }
    pub fn update_chat(&mut self, messages: u64, chatters: u64) {
        if let Some(current) = self.current.as_mut() {
            current.messages = Some(messages);
            current.chatters = Some(chatters);
        }
        self.mark_dirty();
        self.save_if_due();
    }
    pub fn finish(&mut self, at: i64) {
        if let Some(mut current) = self.current.take() {
            if !self.last_game.is_empty() {
                current.games.push(GamePeriod {
                    name: self.last_game.clone(),
                    seconds: at.saturating_sub(self.game_since) as u64,
                });
            }
            self.sessions.retain(|s| s.stream_id != self.current_id);
            self.sessions.insert(0, current);
            self.sessions.truncate(50);
        }
        self.current_id.clear();
        self.last_game.clear();
        self.mark_dirty();
        self.save_now();
    }
    fn mark_dirty(&mut self) {
        self.dirty = true;
    }

    fn save_if_due(&mut self) {
        if !self.dirty
            || self
                .last_saved
                .is_some_and(|last| last.elapsed() < std::time::Duration::from_secs(10))
        {
            return;
        }
        self.save_now();
    }

    fn save_now(&mut self) {
        if !self.dirty {
            return;
        }
        match self.save() {
            Ok(()) => {
                self.dirty = false;
                self.last_saved = Some(Instant::now());
            }
            Err(error) => eprintln!("Не удалось сохранить stream_stats.json: {error}"),
        }
    }

    pub fn current(&self) -> Option<&StreamSession> {
        self.current.as_ref()
    }
    pub fn current_at(&self, at: i64) -> Option<StreamSession> {
        let mut s = self.current.clone()?;
        if !self.last_game.is_empty() {
            s.games.push(GamePeriod {
                name: self.last_game.clone(),
                seconds: at.saturating_sub(self.game_since) as u64,
            });
        }
        Some(s)
    }
    pub fn now() -> i64 {
        now()
    }
}

impl Drop for StreamStats {
    fn drop(&mut self) {
        // Preserve the latest in-memory counters if shutdown happens between
        // periodic persistence intervals.
        self.save_now();
    }
}

#[cfg(test)]
mod tests {
    use super::StreamStats;
    use std::fs;

    fn legacy_json() -> Vec<u8> {
        serde_json::json!({
            "sessions": [{
                "stream_id": "stream-1",
                "started_at": "2026-12-01T12:00:00Z",
                "title": "Legacy stream",
                "samples": [{"at": 100, "viewers": 12}],
                "games": [],
                "last_seen": 130
            }],
            "followers_last": 42,
            "current": null,
            "current_id": "",
            "last_game": "",
            "game_since": 0,
            "last_sample": 0
        })
        .to_string()
        .into_bytes()
    }

    #[test]
    fn migrates_legacy_history_and_creates_backup_once() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("stream_stats.json");
        let backup = dir.path().join("stream_stats.json.pre-v1.bak");
        let original = legacy_json();
        fs::write(&path, &original).unwrap();

        let stats = StreamStats::load_from_path(&path).unwrap();
        assert_eq!(stats.schema_version, super::SCHEMA_VERSION);
        assert_eq!(stats.sessions.len(), 1);
        assert_eq!(stats.sessions[0].stream_id, "stream-1");
        assert_eq!(stats.followers_last, Some(42));
        assert_eq!(fs::read(&backup).unwrap(), original);

        let backup_contents = b"keep existing backup";
        fs::write(&backup, backup_contents).unwrap();
        fs::write(&path, legacy_json()).unwrap();
        let _ = StreamStats::load_from_path(&path).unwrap();
        assert_eq!(fs::read(&backup).unwrap(), backup_contents);
    }

    #[test]
    fn malformed_file_is_preserved() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("stream_stats.json");
        let original = b"{not valid json";
        fs::write(&path, original).unwrap();

        assert!(StreamStats::load_from_path(&path).is_err());
        assert_eq!(fs::read(&path).unwrap(), original);
    }

    #[test]
    fn future_schema_is_rejected_without_overwriting_file() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("stream_stats.json");
        let original = br#"{"schema_version":999,"sessions":[],"followers_last":null,"current":null,"current_id":"","last_game":"","game_since":0,"last_sample":0}"#;
        fs::write(&path, original).unwrap();

        assert!(StreamStats::load_from_path(&path).is_err());
        assert_eq!(fs::read(&path).unwrap(), original);
    }

    #[test]
    fn missing_file_starts_with_current_schema() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("stream_stats.json");

        let stats = StreamStats::load_from_path(&path).unwrap();
        assert_eq!(stats.schema_version, super::SCHEMA_VERSION);
        assert!(stats.sessions.is_empty());
        assert!(!path.exists());
    }

    #[test]
    fn current_schema_round_trips() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("stream_stats.json");
        let stats = StreamStats::default();
        stats.save_to_path(&path).unwrap();

        let loaded = StreamStats::load_from_path(&path).unwrap();
        assert_eq!(loaded.schema_version, super::SCHEMA_VERSION);
        assert!(loaded.sessions.is_empty());
    }
}
