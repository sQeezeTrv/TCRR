//! Persistent local stream analytics corresponding to `gui/stream_stats.py`.
use serde::{Deserialize, Serialize};
use std::{
    fs,
    path::PathBuf,
    time::{Instant, SystemTime, UNIX_EPOCH},
};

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
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct StreamStats {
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
        fs::read(storage_file())
            .ok()
            .and_then(|b| serde_json::from_slice(&b).ok())
            .unwrap_or_default()
    }
    pub fn save(&self) -> Result<(), String> {
        let path = storage_file();
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent).map_err(|e| e.to_string())?;
        }
        let bytes = serde_json::to_vec_pretty(self).map_err(|e| e.to_string())?;
        let tmp = path.with_extension("json.tmp");
        fs::write(&tmp, bytes).map_err(|e| e.to_string())?;
        fs::rename(tmp, path).map_err(|e| e.to_string())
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
