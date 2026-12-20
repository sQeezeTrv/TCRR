//! Logging queue, rotating file sink, and recording counter from `core/setup.py`.
use chrono::Local;
use std::{
    fs::{self, File, OpenOptions},
    io::{self, Write},
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicUsize, Ordering},
        mpsc::{self, Receiver, SyncSender},
        Mutex, OnceLock,
    },
};

pub static RECORDING_COUNT: AtomicUsize = AtomicUsize::new(0);
static FILE_LOG: OnceLock<Mutex<Option<RotatingLog>>> = OnceLock::new();

pub fn sync_recording_count(count: usize) {
    RECORDING_COUNT.store(count, Ordering::Relaxed);
}

pub fn configure_file_log(path: Option<&Path>) -> io::Result<()> {
    let sink = FILE_LOG.get_or_init(|| Mutex::new(None));
    let mut sink = sink
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner);
    *sink = match path {
        Some(path) => Some(RotatingLog::open(path, 1_000_000, 3)?),
        None => None,
    };
    Ok(())
}

fn write_log(level: &str, message: &str) {
    if let Some(sink) = FILE_LOG.get() {
        let mut sink = sink
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        if let Some(sink) = sink.as_mut() {
            let _ = sink.write(level, "ChatRecorder", message);
        }
    }
}

pub fn info(message: impl AsRef<str>) {
    let message = message.as_ref();
    println!("{message}");
    write_log("INFO", message);
}

/// Emit a machine-readable lifecycle event for the Python GUI adapter.
pub fn recording_started(filename: &str) {
    println!(
        "TCRR_EVENT:{}",
        serde_json::json!({"type": "recording_started", "filename": filename})
    );
}

/// Emit a machine-readable lifecycle event before finalizing a recording.
pub fn recording_stopped(filename: &str) {
    println!(
        "TCRR_EVENT:{}",
        serde_json::json!({"type": "recording_stopped", "filename": filename})
    );
}

/// Emit a machine-readable connection state for the Python GUI adapter.
pub fn runtime_status(status: &str) {
    println!(
        "TCRR_EVENT:{}",
        serde_json::json!({"type": "runtime_status", "status": status})
    );
}

pub fn warn(message: impl AsRef<str>) {
    let message = message.as_ref();
    eprintln!("{message}");
    write_log("WARNING", message);
}

pub fn error(message: impl AsRef<str>) {
    let message = message.as_ref();
    eprintln!("{message}");
    write_log("ERROR", message);
}

#[derive(Clone, Debug)]
pub struct LogEvent {
    pub level: u8,
    pub message: String,
}
pub struct LogQueue {
    sender: SyncSender<LogEvent>,
}
impl LogQueue {
    pub fn new(capacity: usize) -> (Self, Receiver<LogEvent>) {
        let (tx, rx) = mpsc::sync_channel(capacity.max(1));
        (Self { sender: tx }, rx)
    }
    pub fn emit(&self, level: u8, message: impl Into<String>) {
        let _ = self.sender.try_send(LogEvent {
            level,
            message: message.into(),
        });
    }
}

pub struct RotatingLog {
    path: PathBuf,
    file: File,
    max_bytes: u64,
    backups: usize,
    written: u64,
}
impl RotatingLog {
    pub fn open(path: impl AsRef<Path>, max_bytes: u64, backups: usize) -> io::Result<Self> {
        let path = path.as_ref().to_path_buf();
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)?;
        }
        let written = fs::metadata(&path).map(|m| m.len()).unwrap_or(0);
        let file = OpenOptions::new().create(true).append(true).open(&path)?;
        Ok(Self {
            path,
            file,
            max_bytes,
            backups,
            written,
        })
    }
    fn rotate(&mut self) -> io::Result<()> {
        self.file.flush()?;
        drop(std::mem::replace(
            &mut self.file,
            OpenOptions::new()
                .create(true)
                .append(true)
                .open(&self.path)?,
        ));
        if self.backups > 0 {
            let last = self.path.with_extension(format!("log.{}", self.backups));
            let _ = fs::remove_file(last);
            for i in (1..self.backups).rev() {
                let from = self.path.with_extension(format!("log.{i}"));
                let to = self.path.with_extension(format!("log.{}", i + 1));
                if from.exists() {
                    let _ = fs::rename(from, to);
                }
            }
            if self.path.exists() {
                let _ = fs::rename(&self.path, self.path.with_extension("log.1"));
            }
        }
        self.file = OpenOptions::new()
            .create(true)
            .append(true)
            .open(&self.path)?;
        self.written = 0;
        Ok(())
    }
    pub fn write(&mut self, level: &str, target: &str, message: &str) -> io::Result<()> {
        let line = format!(
            "{} [{}] {}: {}\n",
            Local::now().format("%Y-%m-%d %H:%M:%S"),
            level,
            target,
            message
        );
        if self.written + line.len() as u64 > self.max_bytes {
            self.rotate()?;
        }
        self.file.write_all(line.as_bytes())?;
        self.file.flush()?;
        self.written += line.len() as u64;
        Ok(())
    }
}
