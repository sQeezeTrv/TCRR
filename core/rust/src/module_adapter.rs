//! Stable, application-neutral API for the reusable Rust modules.
//!
//! This is the only layer an embedding application should need to call.
//! It translates neutral input/output types into the existing archive and
//! recording module APIs. The implementation modules remain private details
//! of this adapter's public contract.
use std::{
    collections::{BTreeSet, HashSet},
    fs::File,
    io::{self, BufRead, Write},
    path::{Path, PathBuf},
};

/// A chat message in the adapter's stable, application-neutral format.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ModuleMessage {
    /// Timestamp formatted as YYYY-MM-DD HH:MM:SS.
    pub timestamp: String,
    pub user: String,
    pub text: String,
}

/// Aggregated participant information without exposing archive internals.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ModuleParticipant {
    pub user: String,
    pub messages: u64,
    pub streams: BTreeSet<String>,
    pub first_message_at: String,
    pub last_message_at: String,
}

/// One search result, including the archive filename it came from.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ModuleSearchResult {
    pub file_name: String,
    pub message: ModuleMessage,
}

/// Result of creating a new recording file.
#[derive(Debug)]
pub struct ModuleRecording {
    pub file: File,
    pub path: PathBuf,
}

/// File digests in commonly used textual formats.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ModuleFileHashes {
    pub sha256: String,
    pub md5: String,
}

fn message_from_internal(message: crate::archive::Message) -> ModuleMessage {
    ModuleMessage {
        timestamp: message.stamp.format("%Y-%m-%d %H:%M:%S").to_string(),
        user: message.user,
        text: message.text,
    }
}

/// Parse one line in the archive format currently supported by the archive module.
pub fn parse_message_line(line: &str) -> Option<ModuleMessage> {
    crate::archive::parse_message_line(line).map(message_from_internal)
}

/// Read messages from any buffered source, including a caller-owned reader.
pub fn visit_reader(
    reader: impl BufRead,
    mut visit: impl FnMut(ModuleMessage) -> bool,
) -> io::Result<()> {
    crate::archive::visit_reader(reader, |message| visit(message_from_internal(message)))
}

/// Read all messages from an archive file, optionally limiting the result count.
pub fn read_messages(
    path: impl AsRef<Path>,
    limit: Option<usize>,
) -> io::Result<Vec<ModuleMessage>> {
    crate::archive::read_messages(path, limit)
        .map(|messages| messages.into_iter().map(message_from_internal).collect())
}

/// Aggregate participants across the archive files in a directory.
pub fn scan_participants(
    directory: impl AsRef<Path>,
) -> io::Result<Vec<ModuleParticipant>> {
    let participants = crate::archive::scan_participants(directory)?;
    let mut result = participants
        .into_values()
        .map(|participant| ModuleParticipant {
            user: participant.user,
            messages: participant.messages,
            streams: participant.streams,
            first_message_at: participant.first.format("%Y-%m-%d %H:%M:%S").to_string(),
            last_message_at: participant.last.format("%Y-%m-%d %H:%M:%S").to_string(),
        })
        .collect::<Vec<_>>();
    result.sort_by(|a, b| a.user.to_lowercase().cmp(&b.user.to_lowercase()));
    Ok(result)
}

/// Search a participant's messages across an archive directory.
pub fn search_messages(
    directory: impl AsRef<Path>,
    user: &str,
    text_query: &str,
    limit: usize,
) -> io::Result<Vec<ModuleSearchResult>> {
    crate::archive::search_user(directory, user, text_query, limit).map(|items| {
        items
            .into_iter()
            .map(|(file_name, message)| ModuleSearchResult {
                file_name,
                message: message_from_internal(message),
            })
            .collect()
    })
}

/// Format one chat line using the recording module's current file format.
pub fn format_chat_line(timestamp: &str, user: &str, text: &str) -> String {
    crate::recording::format_chat_line(timestamp, user, text)
}

/// Create a uniquely named recording file in the supplied directory.
pub fn create_recording(
    directory: impl AsRef<Path>,
    channel: &str,
    fallback_name: &str,
) -> io::Result<ModuleRecording> {
    let (file, path) = crate::recording::create_recording(directory, channel, fallback_name)?;
    Ok(ModuleRecording { file, path })
}

/// Calculate SHA-256 and MD5 digests for a file.
pub fn file_hashes(path: impl AsRef<Path>) -> io::Result<ModuleFileHashes> {
    let (sha256, md5) = crate::recording::file_hashes(path)?;
    Ok(ModuleFileHashes { sha256, md5 })
}

/// Return the conventional metadata sidecar path for a recording.
pub fn metadata_path(recording_path: impl AsRef<Path>) -> PathBuf {
    crate::recording::meta_path_for(recording_path)
}

/// A metadata writer whose implementation is hidden behind the adapter API.
pub struct ModuleMetadataWriter {
    inner: crate::recording::ChatMetaWriter,
}

impl ModuleMetadataWriter {
    /// Open a metadata sidecar file for appending.
    pub fn open(path: impl AsRef<Path>) -> io::Result<Self> {
        Ok(Self {
            inner: crate::recording::ChatMetaWriter::open(path)?,
        })
    }

    /// Attach any caller-owned output sink, such as a buffer, pipe, or file.
    pub fn from_writer(writer: impl Write + Send + 'static) -> Self {
        Self {
            inner: crate::recording::ChatMetaWriter::from_writer(writer),
        }
    }

    /// Write one JSON metadata record.
    pub fn write_record(&mut self, record: &serde_json::Value) -> io::Result<()> {
        self.inner.write(record)
    }

    /// Write a user metadata record only when its appearance data changes.
    pub fn write_user(
        &mut self,
        display_name: &str,
        login: &str,
        color: &str,
        badges: Vec<serde_json::Value>,
    ) -> io::Result<()> {
        self.inner.user(display_name, login, color, badges)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;

    #[test]
    fn adapter_parses_into_its_own_message_type() {
        let message = parse_message_line("[2026-12-21 12:34:56] viewer: hello").unwrap();
        assert_eq!(message.timestamp, "2026-12-21 12:34:56");
        assert_eq!(message.user, "viewer");
        assert_eq!(message.text, "hello");
    }

    #[test]
    fn adapter_reader_supports_caller_owned_input() {
        let input = Cursor::new(
            b"[2026-12-21 12:34:56] viewer: hello\nnot a message\n".to_vec(),
        );
        let mut messages = Vec::new();
        visit_reader(input, |message| {
            messages.push(message);
            true
        })
        .unwrap();
        assert_eq!(messages.len(), 1);
        assert_eq!(messages[0].text, "hello");
    }

    #[test]
    fn adapter_keeps_recording_format_behind_its_api() {
        assert_eq!(
            format_chat_line("2026-12-21 12:34:56", "viewer", "hello"),
            "[2026-12-21 12:34:56] viewer: hello\n"
        );
    }
}

/// Load stream statistics from an application-selected file.
pub fn load_stream_stats(path: impl AsRef<Path>) -> Result<crate::stats::StreamStats, String> {
    crate::stats::StreamStats::load_from_path(path.as_ref())
}

/// Persist stream statistics to an application-selected file.
pub fn save_stream_stats(
    stats: &crate::stats::StreamStats,
    path: impl AsRef<Path>,
) -> Result<(), String> {
    stats.save_to_path(path.as_ref())
}

/// Remove expired recording files while preserving currently active paths.
pub fn cleanup_old_recordings(
    directory: impl AsRef<Path>,
    max_age_days: u64,
    active: &HashSet<PathBuf>,
) -> io::Result<usize> {
    crate::recording::cleanup_old_logs(directory, max_age_days, active)
}
