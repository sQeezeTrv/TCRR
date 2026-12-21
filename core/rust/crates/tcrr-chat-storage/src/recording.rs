//! Recording file primitives for the Rust Twitch chat and recording runtime.
use chrono::Local;
use md5::Md5;
use regex::Regex;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::sync::OnceLock;
use std::{
    collections::{HashMap, HashSet},
    fs::{self, File, OpenOptions},
    io::{self, Read, Write},
    path::{Path, PathBuf},
    time::{Duration, SystemTime},
};

pub fn file_hashes(path: impl AsRef<Path>) -> io::Result<(String, String)> {
    let mut file = File::open(path)?;
    let mut sha = Sha256::new();
    let mut md5 = Md5::new();
    let mut buf = [0u8; 65536];
    loop {
        let n = file.read(&mut buf)?;
        if n == 0 {
            break;
        }
        sha.update(&buf[..n]);
        md5.update(&buf[..n]);
    }
    Ok((
        format!("{:x}", sha.finalize()),
        format!("{:x}", md5.finalize()),
    ))
}

pub fn meta_path_for(path: impl AsRef<Path>) -> PathBuf {
    let path = path.as_ref();
    path.with_file_name(format!(
        "{}.meta.jsonl",
        path.file_stem().unwrap_or_default().to_string_lossy()
    ))
}

pub struct ChatMetaWriter {
    writer: Box<dyn Write + Send>,
    users: HashMap<String, (String, Vec<Value>)>,
}
impl ChatMetaWriter {
    pub fn open(path: impl AsRef<Path>) -> io::Result<Self> {
        Ok(Self {
            writer: Box::new(OpenOptions::new().create(true).append(true).open(path)?),
            users: HashMap::new(),
        })
    }
    /// Build a metadata writer over any owned output sink (file, buffer, pipe, etc.).
    /// The caller controls where the metadata is stored or transmitted.
    pub fn from_writer(writer: impl Write + Send + 'static) -> Self {
        Self {
            writer: Box::new(writer),
            users: HashMap::new(),
        }
    }

    pub fn write(&mut self, value: &Value) -> io::Result<()> {
        serde_json::to_writer(&mut self.writer, value)?;
        self.writer.write_all(b"\n")?;
        self.writer.flush()
    }
    pub fn user(
        &mut self,
        nick: &str,
        login: &str,
        color: &str,
        badges: Vec<Value>,
    ) -> io::Result<()> {
        let key = nick.to_lowercase();
        let sig = (color.to_string(), badges.clone());
        if self.users.get(&key) != Some(&sig) {
            self.users.insert(key, sig);
            self.write(
                &json!({"t":"user","nick":nick,"login":login,"color":color,"badges":badges}),
            )?;
        }
        Ok(())
    }
}

pub fn safe_channel_name(channel: &str, fallback: &str) -> String {
    let name: String = channel
        .chars()
        .map(|c| {
            if c.is_alphanumeric() || c == '-' || c == '_' {
                c
            } else {
                '_'
            }
        })
        .collect();
    if name.is_empty() {
        fallback.to_string()
    } else {
        name
    }
}

/// Create a unique timestamped recording using exclusive creation, matching the
/// Python filename convention and collision suffixes.
pub fn create_recording(
    dir: impl AsRef<Path>,
    channel: &str,
    fallback: &str,
) -> io::Result<(File, PathBuf)> {
    let dir = dir.as_ref();
    fs::create_dir_all(dir)?;
    let safe = safe_channel_name(channel, fallback);
    let stamp = Local::now().format("%Y-%m-%d_%H-%M-%S").to_string();
    for n in 0..100 {
        let suffix = if n == 0 {
            String::new()
        } else {
            format!("_{n}")
        };
        let path = dir.join(format!("{safe}_{stamp}{suffix}.txt"));
        match OpenOptions::new().write(true).create_new(true).open(&path) {
            Ok(file) => return Ok((file, path)),
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
            Err(e) => return Err(e),
        }
    }
    Err(io::Error::new(
        io::ErrorKind::AlreadyExists,
        format!("Не удалось подобрать свободное имя файла для {safe}_{stamp}"),
    ))
}

pub fn format_chat_line(timestamp: &str, nick: &str, text: &str) -> String {
    format!(
        "[{timestamp}] {nick}: {}\n",
        text.replace(['\r', '\n'], " ")
    )
}

pub fn cleanup_old_logs(
    directory: impl AsRef<Path>,
    max_age_days: u64,
    active: &HashSet<PathBuf>,
) -> io::Result<usize> {
    if max_age_days == 0 {
        return Ok(0);
    }
    static PATTERN: OnceLock<Regex> = OnceLock::new();
    let re = PATTERN.get_or_init(|| {
        Regex::new(r".+_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}(?:_\d+)?\.txt$").unwrap()
    });
    let cutoff = SystemTime::now()
        .checked_sub(Duration::from_secs(max_age_days.saturating_mul(86400)))
        .unwrap_or(SystemTime::UNIX_EPOCH);
    let mut removed = 0;
    for entry in fs::read_dir(directory)? {
        let path = match entry {
            Ok(e) => e.path(),
            Err(_) => continue,
        };
        if active.contains(&path)
            || !path.is_file()
            || !re.is_match(&path.file_name().unwrap_or_default().to_string_lossy())
        {
            continue;
        }
        let old = fs::metadata(&path)
            .and_then(|m| m.modified())
            .is_ok_and(|t| t < cutoff);
        if old {
            if fs::remove_file(&path).is_err() {
                // Match the recorder: one locked/unreadable stale file must not
                // prevent a new recording from starting.
                continue;
            }
            let meta = meta_path_for(&path);
            let _ = fs::remove_file(meta);
            removed += 1;
        }
    }
    Ok(removed)
}

#[cfg(test)]
mod reusable_sink_tests {
    use super::ChatMetaWriter;
    use serde_json::json;
    use std::sync::{Arc, Mutex};

    #[derive(Clone, Default)]
    struct SharedBuffer(Arc<Mutex<Vec<u8>>>);
    impl std::io::Write for SharedBuffer {
        fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
            self.0.lock().unwrap().extend_from_slice(bytes);
            Ok(bytes.len())
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }

    #[test]
    fn metadata_writer_accepts_a_caller_owned_sink() {
        let sink = SharedBuffer::default();
        let output = sink.0.clone();
        let mut writer = ChatMetaWriter::from_writer(sink);
        writer.write(&json!({"t":"custom","value":42})).unwrap();
        let text = String::from_utf8(output.lock().unwrap().clone()).unwrap();
        assert_eq!(text, "{\"t\":\"custom\",\"value\":42}\n");
    }
}
