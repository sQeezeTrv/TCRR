//! Rust archive reader/search replacing the non-Qt data layer of
//! `gui/workspace_pages.py`.
use chrono::NaiveDateTime;
use regex::Regex;
use std::{
    collections::{BTreeSet, HashMap},
    fs,
    io::{self, BufRead, BufReader},
    path::{Path, PathBuf},
    sync::OnceLock,
};

#[derive(Clone, Debug)]
pub struct Message {
    pub stamp: NaiveDateTime,
    pub user: String,
    pub text: String,
}
#[derive(Clone, Debug)]
pub struct Participant {
    pub user: String,
    pub messages: u64,
    pub streams: BTreeSet<String>,
    pub first: NaiveDateTime,
    pub last: NaiveDateTime,
}
fn chat_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(r"^\[(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})\] ([^:]+?): ?(.*)$").unwrap()
    })
}

/// Visit parsed messages one line at a time. Return `false` from the callback
/// to stop reading early.
/// Parse one line in the default TCRR-compatible chat format.
pub fn parse_message_line(line: &str) -> Option<Message> {
    let c = chat_regex().captures(line)?;
    let stamp =
        NaiveDateTime::parse_from_str(&format!("{} {}", &c[1], &c[2]), "%Y-%m-%d %H:%M:%S").ok()?;
    Some(Message {
        stamp,
        user: c[3].trim().into(),
        text: c[4].into(),
    })
}

/// Visit messages from any buffered input. This lets embedding applications
/// supply their own file, decompressor, network stream, or in-memory cursor.
pub fn visit_reader(
    reader: impl BufRead,
    mut visit: impl FnMut(Message) -> bool,
) -> io::Result<()> {
    for line in reader.lines() {
        let line = match line {
            Ok(value) => value,
            Err(_) => continue,
        };
        if let Some(message) = parse_message_line(&line) {
            if !visit(message) {
                break;
            }
        }
    }
    Ok(())
}

/// Visit parsed messages one line at a time. Return false from the callback
/// to stop reading early.
pub fn visit_messages(
    path: impl AsRef<Path>,
    visit: impl FnMut(Message) -> bool,
) -> io::Result<()> {
    let file = fs::File::open(path)?;
    visit_reader(BufReader::new(file), visit)
}

pub fn iter_messages(path: impl AsRef<Path>) -> io::Result<Vec<Message>> {
    let mut out = Vec::new();
    visit_messages(path, |message| {
        out.push(message);
        true
    })?;
    Ok(out)
}
pub fn read_messages(path: impl AsRef<Path>, limit: Option<usize>) -> io::Result<Vec<Message>> {
    if limit == Some(0) {
        // Preserve the usual missing-file error while avoiding an unnecessary scan.
        fs::File::open(path)?;
        return Ok(Vec::new());
    }
    let mut messages = Vec::new();
    visit_messages(path, |message| {
        messages.push(message);
        limit.is_none_or(|n| messages.len() < n)
    })?;
    Ok(messages)
}

pub fn archive_files(directory: impl AsRef<Path>) -> io::Result<Vec<PathBuf>> {
    let mut files = fs::read_dir(directory)?
        .filter_map(Result::ok)
        .map(|e| e.path())
        .filter(|p| p.is_file() && p.extension().is_some_and(|x| x == "txt"))
        .collect::<Vec<_>>();
    files.sort_by_key(|p| std::cmp::Reverse(fs::metadata(p).and_then(|m| m.modified()).ok()));
    Ok(files)
}
pub fn scan_participants(directory: impl AsRef<Path>) -> io::Result<HashMap<String, Participant>> {
    let mut profiles = HashMap::new();
    for path in archive_files(directory)? {
        let filename = path
            .file_name()
            .unwrap_or_default()
            .to_string_lossy()
            .to_string();
        visit_messages(&path, |m| {
            let key = m.user.to_lowercase();
            let profile = profiles.entry(key).or_insert_with(|| Participant {
                user: m.user.clone(),
                messages: 0,
                streams: BTreeSet::new(),
                first: m.stamp,
                last: m.stamp,
            });
            profile.messages += 1;
            profile.streams.insert(filename.clone());
            profile.first = profile.first.min(m.stamp);
            profile.last = profile.last.max(m.stamp);
            true
        })?;
    }
    Ok(profiles)
}
pub fn search_user(
    directory: impl AsRef<Path>,
    user: &str,
    query: &str,
    limit: usize,
) -> io::Result<Vec<(String, Message)>> {
    let target = user.to_lowercase();
    let needle = query.to_lowercase();
    let mut found = Vec::new();
    for path in archive_files(directory)? {
        let name = path
            .file_name()
            .unwrap_or_default()
            .to_string_lossy()
            .to_string();
        visit_messages(&path, |m| {
            let actual = m
                .user
                .rsplit_once(" (")
                .and_then(|(_, s)| s.strip_suffix(')'))
                .unwrap_or(&m.user)
                .to_lowercase();
            if actual == target && (needle.is_empty() || m.text.to_lowercase().contains(&needle)) {
                found.push((name.clone(), m));
            }
            true
        })?;
    }
    found.sort_by_key(|(_, m)| m.stamp);
    if found.len() > limit {
        found.drain(..found.len() - limit);
    }
    Ok(found)
}
